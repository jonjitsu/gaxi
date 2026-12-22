"""Bounded capability discovery and capability detail."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gaxi.capability import UnsupportedError
from gaxi.document import Aggregate, Document, Lines, Mapping, Scalar, Table
from gaxi.issue_ref import is_project_issue_route, reference_command
from gaxi.naming import command, shell_quote
from gaxi.policy import entity_field_rows, schema_field_names
from gaxi.suggestions import build, capabilities, capability, collect, lines

if TYPE_CHECKING:
    from collections.abc import Sequence

    from gaxi.capability import Capability
    from gaxi.jsonshape import JsonObject, JsonValue
    from gaxi.policy import Properties
    from gaxi.session import Session
    from gaxi.swagger import Description

DEFAULT_LIMIT = 20
SUMMARY_LIMIT = 160
MAX_PROJECTION_HINT = 4
POLICY_PROPERTIES = ("effect", "confirmation", "retry", "response", "entity", "projection")
JQ_RESPONSE_KINDS = frozenset({"collection", "object"})
JQ_TRANSFORM = "--jq <expr>"
JQ_OPTION = f"--jq {shell_quote('<expr>')}"


def run(session: Session, terms: Sequence[str]) -> Document:
    """List advertised capabilities, filtered by search terms."""
    catalog = session.catalog
    policy = session.policy
    matched = catalog.search(terms)
    discovery = session.options.discovery
    limit = discovery.limit or DEFAULT_LIMIT
    page = discovery.page or 1
    start = (page - 1) * limit
    window = matched[start:start + limit]

    document = Document()
    document.add("count", Aggregate(len(window), len(matched)))
    document.add("catalog", Scalar(len(catalog.available())))
    document.add("page", Scalar(page))
    unavailable = catalog.unavailable()
    if unavailable:
        document.add("unavailable", Scalar(len(unavailable)))
    rows: list[list[JsonValue]] = [
        [cap.method.upper(), cap.path, _summary(cap), policy.resolve(cap).effect]
        for cap in window
    ]
    document.add("capabilities", Table(["method", "path", "summary", "effect"], rows))
    rendered = lines(*_list_help(window, matched, terms, page, limit), _jq_help(session, window))
    _attach_help(document, rendered)
    return document


def _jq_help(session: Session, window: Sequence[Capability]) -> str | None:
    """A `--jq` template for the first capability on the page with a JSON body."""
    for cap in window:
        props = session.policy.resolve(cap)
        if _supports_jq(props):
            flags = _confirmation_flags(props)
            return command(cap.method, _example_path(cap), options=[*flags, JQ_OPTION])
    return None


def _supports_jq(props: Properties) -> bool:
    """Whether the resolved success response is JSON that `--jq` can transform.

    This is the same resolved kind the response classifier receives, so the hint
    appears exactly where `--jq` is accepted at runtime.
    """
    return props.response in JQ_RESPONSE_KINDS


def _summary(cap: Capability) -> str:
    return _clip(cap.summary or cap.operation_id or "")


def _clip(text: str) -> str:
    return text if len(text) <= SUMMARY_LIMIT else text[: SUMMARY_LIMIT - 1] + "…"


def _description(text: JsonValue) -> str:
    """One input description on a single line, clipped to the summary limit."""
    return _clip(" ".join(text.split())) if isinstance(text, str) else ""


def _list_help(
    window: Sequence[Capability],
    matched: Sequence[Capability],
    terms: Sequence[str],
    page: int,
    limit: int,
) -> list[str]:
    suggestions: list[str | None] = []
    if window:
        suggestions.append(capability(window[0].key))
    if page * limit < len(matched):
        suggestions.append(capabilities(*terms, page=page + 1))
    elif not terms:
        suggestions.append(capabilities("issue"))
    return build(*suggestions)


def detail(session: Session, selector: str) -> Document:
    """Inspect one capability without expanding referenced schema trees."""
    catalog = session.catalog
    cap = catalog.select(selector)
    props = session.policy.resolve(cap)

    document = Document()
    mapping = Mapping()
    mapping.add("key", Scalar(cap.key))
    if cap.operation_id:
        mapping.add("operation_id", Scalar(cap.operation_id))
    if cap.summary:
        mapping.add("summary", Scalar(cap.summary))
    if cap.tags:
        mapping.add("tags", Scalar(",".join(cap.tags)))
    if not cap.available:
        mapping.add("available", Scalar(value=False))
        mapping.add("reason", Scalar(cap.unsupported))
        document.add("capability", mapping)
        _attach_help(document, lines(capabilities()))
        return document
    _add_execution_properties(mapping, props)
    document.add("capability", mapping)

    document.add("inputs", Table(
        ["name", "location", "type", "required", "description"],
        _input_rows(cap, session.catalog.description)))
    document.add("responses", Table(
        ["status", "shape", "entity"],
        [[status, spec.kind, spec.entity_ref or ""]
         for status, spec in sorted(cap.responses.items())],
    ))
    _attach_entity_fields(document, session.catalog.description, cap, props.projection)
    document.add("policy", Table(
        ["property", "value", "source"],
        [[name, _property_value(getattr(props, name)), props.sources.get(name, "fallback")]
         for name in POLICY_PROPERTIES
         if getattr(props, name) is not None],
    ))
    _attach_help(document, lines(*_capability_help(cap, props)))
    return document


def _add_execution_properties(mapping: Mapping, props: Properties) -> None:
    """The resolved policy, projection, and `--jq` hint of one available capability."""
    mapping.add("effect", Scalar(props.effect))
    mapping.add("confirmation", Scalar(props.confirmation))
    mapping.add("retry", Scalar(props.retry))
    mapping.add("response", Scalar(props.response))
    mapping.add("entity", Scalar(props.entity))
    if props.projection:
        mapping.add("projection", Scalar(",".join(props.projection)))
    if _supports_jq(props):
        mapping.add("transform", Scalar(JQ_TRANSFORM))


def _attach_help(document: Document, rendered: Lines | None) -> None:
    if rendered is not None:
        document.add("help", rendered)


def _attach_entity_fields(
    document: Document,
    description: Description,
    cap: Capability,
    projection: Sequence[str] | None,
) -> None:
    rows = entity_field_rows(description, cap.success_response(), projection)
    if rows:
        document.add("entity_fields", Table(["name", "type", "projected"], rows))


def _property_value(value: JsonValue) -> JsonValue:
    return ",".join(str(item) for item in value) if isinstance(value, list) else value


def _input_rows(cap: Capability, description: Description) -> list[list[JsonValue]]:
    rows: list[list[JsonValue]] = [
        [
            param.name,
            param.binding_location,
            param.type or "string",
            bool(param.required),
            _description(param.description),
        ]
        for param in cap.params
        if param.location != "body"
    ]
    body_schema = cap.body.schema if cap.body and cap.body.schema else {}
    required_names = body_schema.get("required") or []
    rows += [
        _body_row(description, name, schema, required=name in required_names)
        for name, schema in _body_properties(cap).items()
    ]
    return rows


def _body_row(
    description: Description,
    name: str,
    schema: JsonValue,
    *,
    required: bool,
) -> list[JsonValue]:
    """One body property, following a `$ref` to the schema it names."""
    fields = _property_fields(description, schema)
    return [
        name,
        "body",
        fields.get("type", "string"),
        required,
        _description(fields.get("description")),
    ]


def _property_fields(description: Description, schema: JsonValue) -> JsonObject:
    """The schema a body property names, or the property's own metadata if it names none.

    Following a `$ref` only enriches the row. An external or dangling reference keeps
    the property as declared, so the detail view still renders.
    """
    try:
        resolved = description.resolve(schema or {})
    except UnsupportedError:
        resolved = schema
    return resolved if isinstance(resolved, dict) else {}


def _body_properties(cap: Capability) -> JsonObject:
    if cap.body is None or not isinstance(cap.body.schema, dict):
        return {}
    properties: JsonObject = cap.body.schema.get("properties") or {}
    return properties


def _example_path(cap: Capability) -> str:
    """The capability path with each whole-segment parameter as a `<name>` placeholder."""
    example = cap.path
    for segment in cap.path.strip("/").split("/"):
        if segment.startswith("{") and segment.endswith("}"):
            example = example.replace(segment, f"<{segment[1:-1]}>")
    return example


def _capability_help(cap: Capability, props: Properties) -> list[str]:
    example = _example_path(cap)
    flags = _confirmation_flags(props)
    suggestions = [command(cap.method, example, options=flags)]
    if is_project_issue_route(cap):
        suggestions.append(reference_command(cap.method, example, flags))
    fields = schema_field_names(cap.success_response())
    if fields:
        projection = ",".join(fields[:MAX_PROJECTION_HINT])
        suggestions.append(command(cap.method, example, options=[f"--fields {projection}"]))
    return collect(*suggestions)


def _confirmation_flags(props: Properties) -> list[str]:
    if props.confirmation == "required":
        return ["--yes"]
    if props.confirmation == "unknown":
        return ["--allow-unknown"]
    return []
