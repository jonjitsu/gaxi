"""Swagger 2.0 and OpenAPI 3.0 compiler.

The compiler normalizes an instance description into a capability catalog. It
never exposes Swagger or OpenAPI objects to the rest of the bridge, and an
unsupported construct disables only the capability that contains it.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from gaxi.capability import Capability, Param, ResponseSpec, UnsupportedError
from gaxi.http import FIRST_SUCCESS

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from gaxi.jsonshape import JsonObject, JsonValue

SCALAR_TYPES = {"string", "integer", "number", "boolean"}
BINDABLE_LOCATIONS = {"query", "body", "formData"}
PARAMETER_LOCATIONS = ("path", "query", "header", "body", "formData")
HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
MAX_REFERENCE_DEPTH = 16
REDIRECT_STATUSES = range(300, 400)
EMPTY_STATUSES = (204, 304)
# OpenAPI 3 keeps these under `schema`; Swagger 2 keeps them on the parameter.
TYPED_FIELDS = ("type", "format", "enum", "default", "items")
JSON_MEDIA = "application/json"
OTHER_MEDIA_RANK = 2  # JSON is rank 0, a `+json` suffix rank 1
SWAGGER_SCHEMA_POINTER = "#/definitions/"
OPENAPI_SCHEMA_POINTER = "#/components/schemas/"


class Description:
    """A parsed instance description."""

    def __init__(self, raw: JsonObject) -> None:
        self.raw = raw
        self.base_path = raw.get("basePath") or _server_path(raw) or "/"
        info = raw.get("info") or {}
        self.title = info.get("title") or ""
        self.version = info.get("version") or ""
        self.schemes = list(raw.get("schemes") or [])
        self.security_definitions = dict(raw.get("securityDefinitions") or {})

    def resolve(self, node: JsonValue) -> JsonValue:
        """Resolve internal `$ref` values one level at a time, with a cycle bound."""
        seen = 0
        while isinstance(node, dict) and "$ref" in node:
            ref = node["$ref"]
            seen += 1
            if seen > MAX_REFERENCE_DEPTH:
                msg = f"cyclic reference {ref}"
                raise UnsupportedError(msg)
            node = self._dereference(ref)
        return node

    def schema_ref(self, name: str) -> str:
        """The internal JSON pointer to a named schema in this description's dialect.

        `name` is a schema name as a `$ref` spells it, so it is already a valid
        pointer token. OpenAPI 3 keeps schemas under `components`; Swagger 2
        keeps them at the top level.
        """
        prefix = OPENAPI_SCHEMA_POINTER if "openapi" in self.raw else SWAGGER_SCHEMA_POINTER
        return prefix + name

    def _dereference(self, ref: JsonValue) -> JsonValue:
        """Follow one internal JSON pointer."""
        if not isinstance(ref, str) or not ref.startswith("#/"):
            msg = f"external reference {ref}"
            raise UnsupportedError(msg)
        target: JsonValue = self.raw
        for raw_part in ref[2:].split("/"):
            part = raw_part.replace("~1", "/").replace("~0", "~")
            if not isinstance(target, dict) or part not in target:
                msg = f"unresolvable reference {ref}"
                raise UnsupportedError(msg)
            target = target[part]
        return target


def _server_path(raw: JsonObject) -> str:
    """The path of the first OpenAPI 3 server, or empty when it names none.

    A server may be a bare path (`/api/v1`) or an absolute URL; only its path
    component is the base path. Relative server URLs are not resolvable here.
    """
    servers = raw.get("servers")
    if not isinstance(servers, list) or not servers or not isinstance(servers[0], dict):
        return ""
    url = servers[0].get("url")
    if not isinstance(url, str):
        return ""
    path = urlsplit(url).path
    return path.rstrip("/") if path.startswith("/") else ""


def _ref_name(node: JsonValue) -> str | None:
    ref = node.get("$ref") if isinstance(node, dict) else None
    return ref.rsplit("/", 1)[-1] if isinstance(ref, str) else None


def _described(own: JsonValue, schema: JsonValue) -> str:
    """A parameter's own description, else the description of the schema it declares."""
    if own:
        return str(own)
    if isinstance(schema, dict):
        return str(schema.get("description") or "")
    return ""


def _declared_schema(description: Description, raw: JsonObject) -> JsonValue:
    """The resolved schema an OpenAPI 3 parameter declares under `schema`, or None."""
    declared = raw.get("schema")
    return description.resolve(declared) if isinstance(declared, dict) else None


def _param(description: Description, raw: JsonValue) -> Param:
    raw = description.resolve(raw)
    location = raw.get("in")
    name = raw.get("name")
    if not location or not name:
        msg = "parameter without a name or location"
        raise UnsupportedError(msg)
    if location not in PARAMETER_LOCATIONS:
        msg = f"unsupported parameter location {location}"
        raise UnsupportedError(msg)
    if location == "body":
        schema = description.resolve(raw.get("schema") or {})
        return Param(
            name=name,
            location=location,
            required=bool(raw.get("required")),
            type="object",
            description=_described(raw.get("description"), schema),
            schema=schema,
        )
    typed = _typed_fields(description, raw)
    type_, items = _param_type(typed, name)
    items_type = items.get("type") if type_ == "array" else None
    return Param(
        name=name,
        location=location,
        required=bool(raw.get("required")),
        type=type_,
        enum=typed.get("enum"),
        items_type=items_type,
        items_enum=items.get("enum"),
        description=_described(raw.get("description"), _declared_schema(description, raw)),
        default=typed.get("default"),
    )


def _typed_fields(description: Description, raw: JsonObject) -> JsonObject:
    """The type fields of a non-body parameter, from `schema` when it is present.

    OpenAPI 3 moves `type`, `format`, `enum`, `default`, and `items` under
    `schema`; Swagger 2 keeps them on the parameter itself.
    """
    declared = raw.get("schema")
    schema = description.resolve(declared) if isinstance(declared, dict) else {}
    typed: JsonObject = {
        field: schema[field] if field in schema else raw.get(field) for field in TYPED_FIELDS
    }
    if isinstance(typed.get("items"), dict):
        typed["items"] = description.resolve(typed["items"])
    return typed


def _param_type(raw: JsonObject, name: str) -> tuple[str, JsonObject]:
    """The declared parameter type and its item schema, both supported."""
    type_ = raw.get("type")
    if type_ not in SCALAR_TYPES | {"array", "file"}:
        msg = f"unsupported parameter type {type_!r} for {name}"
        raise UnsupportedError(msg)
    items: JsonObject = raw.get("items") or {}
    if type_ == "array" and items.get("type") not in SCALAR_TYPES:
        msg = f"unsupported array item type {items.get('type')!r} for {name}"
        raise UnsupportedError(msg)
    return str(type_), items


def _response(
    description: Description,
    status: int,
    raw: JsonValue,
    produces: Sequence[str],
) -> ResponseSpec:
    raw = description.resolve(raw)
    headers = dict(raw.get("headers") or {})
    schema_node = raw.get("schema")
    from_content = False
    content = raw.get("content")
    if schema_node is None and isinstance(content, dict):
        # OpenAPI 3: the schema lives under the media type this response offers.
        chosen = _media_entry(content, fallback=True)
        if chosen is not None:
            _, media = chosen
            schema_node = media.get("schema")
            produces = list(content)
            from_content = True
    if schema_node is None:
        return ResponseSpec(
            status=status,
            kind=_bodiless_kind(status),
            headers=headers,
            description=raw.get("description") or "",
        )
    kind, schema, entity_ref = _shape(description, schema_node, from_content=from_content)
    if kind in {"object", "collection"} and _only_text(produces):
        kind = "text"
    return ResponseSpec(
        status=status,
        kind=kind,
        schema=schema,
        entity_ref=entity_ref,
        headers=headers,
        description=raw.get("description") or "",
    )


def _bodiless_kind(status: int) -> str:
    """What a response with no declared schema is."""
    if status in REDIRECT_STATUSES:
        return "redirect"
    if status in EMPTY_STATUSES or status < FIRST_SUCCESS:
        return "empty"
    return "unknown"


def _shape(
    description: Description,
    schema_node: JsonValue,
    *,
    from_content: bool = False,
) -> tuple[str, JsonObject, str | None]:
    """The response kind, resolved schema, and referenced entity.

    OpenAPI 3 has no `type: file`; a binary string in a response body is one.
    """
    entity_ref = _ref_name(schema_node)
    schema = description.resolve(schema_node)
    schema_type = schema.get("type")
    if schema_type == "array":
        items = schema.get("items") or {}
        resolved = {"type": "array", "items": description.resolve(items)}
        return "collection", resolved, _ref_name(items) or entity_ref
    if from_content and schema_type == "string" and schema.get("format") == "binary":
        return "file", schema, entity_ref
    kinds = {"file": "file", "string": "text"}
    return kinds.get(schema_type, "object"), schema, entity_ref


def _only_text(produces: Sequence[str]) -> bool:
    return bool(produces) and all(
        media.startswith("text/") or media == "text/html" for media in produces
    )


def compile_description(raw: JsonObject) -> tuple[list[Capability], Description]:
    """Compile a Swagger 2.0 or OpenAPI 3.0 document into capabilities.

    Returns `(capabilities, description)`. Capabilities whose Swagger contains a
    construct v1 does not support are returned with an `unsupported` reason.
    """
    description = Description(raw)
    produces = list(raw.get("produces") or [])
    consumes = list(raw.get("consumes") or [])
    capabilities: list[Capability] = []
    for path, path_item in (raw.get("paths") or {}).items():
        if not isinstance(path_item, dict):
            continue
        shared = path_item.get("parameters") or []
        capabilities.extend(
            _capability(
                description,
                method,
                path,
                operation,
                shared,
                produces=produces,
                consumes=consumes,
            )
            for method, operation in _operations(path_item)
        )
    capabilities.sort(key=lambda cap: cap.key)
    return capabilities, description


def _operations(path_item: JsonObject) -> list[tuple[str, JsonObject]]:
    """Every advertised operation on one path, keyed by lowercase method."""
    return [
        (method.lower(), operation)
        for method, operation in path_item.items()
        if method.lower() in HTTP_METHODS and isinstance(operation, dict)
    ]


def _capability(
    description: Description,
    method: str,
    path: str,
    operation: JsonObject,
    shared: Sequence[JsonValue],
    *,
    produces: Sequence[str],
    consumes: Sequence[str],
) -> Capability:
    operation_produces, operation_consumes = _operation_media(
        description,
        operation,
        produces,
        consumes,
    )
    base = _base_fields(method, path, operation, operation_produces, operation_consumes)
    try:
        params = _params(description, shared, operation)
        responses = _responses(description, operation, operation_produces)
        _check_path_params(path, params)
    except UnsupportedError as exc:
        return Capability(unsupported=str(exc), **base)
    body = next((param for param in params if param.location == "body"), None)
    return Capability(params=params, body=body, responses=responses, **base)


def _operation_media(
    description: Description,
    operation: JsonObject,
    produces: Sequence[str],
    consumes: Sequence[str],
) -> tuple[list[str], list[str]]:
    """The produces and consumes media types of one operation.

    OpenAPI 3 declares media types per response and request body, not per
    operation, so they are inferred from those when the operation names none.
    """
    response_nodes = (operation.get("responses") or {}).values()
    operation_produces = list(operation.get("produces") or produces) or _content_media(
        description,
        response_nodes,
    )
    operation_consumes = list(operation.get("consumes") or consumes) or _content_media(
        description,
        [operation.get("requestBody")],
    )
    return operation_produces, operation_consumes


def _params(
    description: Description,
    shared: Sequence[JsonValue],
    operation: JsonObject,
) -> list[Param]:
    """The path-level and operation parameters, then the request body when present."""
    params = [_param(description, raw) for raw in [*shared, *(operation.get("parameters") or [])]]
    if operation.get("requestBody") is not None:
        params.append(_request_body(description, operation["requestBody"]))
    return params


def _base_fields(
    method: str,
    path: str,
    operation: JsonObject,
    produces: Sequence[str],
    consumes: Sequence[str],
) -> JsonObject:
    """The capability fields that never depend on an unsupported construct."""
    return {
        "method": method,
        "path": path,
        "operation_id": operation.get("operationId") or "",
        "summary": operation.get("summary") or "",
        "description": operation.get("description") or "",
        "tags": list(operation.get("tags") or []),
        "produces": list(produces),
        "consumes": list(consumes),
    }


def _content_media(description: Description, nodes: Iterable[JsonValue]) -> list[str]:
    """The media types OpenAPI 3 `content` maps declare, in order, without raising.

    Unresolvable nodes are skipped here; the capability that holds them reports
    the failure when its responses or body compile.
    """
    found: dict[str, None] = {}
    for node in nodes:
        found.update(dict.fromkeys(_declared_media(description, node)))
    return list(found)


def _declared_media(description: Description, node: JsonValue) -> list[str]:
    try:
        resolved = description.resolve(node)
    except UnsupportedError:
        return []
    content = resolved.get("content") if isinstance(resolved, dict) else None
    return list(content) if isinstance(content, dict) else []


def _request_body(description: Description, raw: JsonValue) -> Param:
    """The OpenAPI 3 `requestBody` as the capability's body parameter.

    The bridge sends bodies as JSON, so a request body that offers no JSON
    media type disables its capability rather than binding a wrong encoding.
    """
    body = description.resolve(raw)
    if not isinstance(body, dict):
        msg = "malformed request body"
        raise UnsupportedError(msg)
    chosen = _media_entry(body.get("content"), fallback=False)
    if chosen is None:
        offered = ", ".join(sorted(body.get("content") or {})) or "none"
        msg = f"unsupported request body media types {offered}"
        raise UnsupportedError(msg)
    _, media = chosen
    schema = description.resolve(media.get("schema") or {})
    return Param(
        name=body.get("x-originalParamName") or "body",
        location="body",
        required=bool(body.get("required")),
        type="object",
        description=_described(body.get("description"), schema),
        schema=schema,
    )


def _media_entry(content: JsonValue, *, fallback: bool) -> tuple[str, JsonObject] | None:
    """The JSON media type of an OpenAPI 3 `content` map, then other JSON-like ones.

    With `fallback`, the first declared media type is used when none is JSON-like.
    """
    if not isinstance(content, dict):
        return None
    entries: list[tuple[str, JsonObject]] = [
        (media, value) for media, value in content.items() if isinstance(value, dict)
    ]
    if not entries:
        return None
    best = min(entries, key=lambda entry: _json_rank(entry[0]))
    if fallback or _json_rank(best[0]) < OTHER_MEDIA_RANK:
        return best
    return None


def _json_rank(media: str) -> int:
    """Preference among request or response media types: JSON first, then `+json`."""
    base = media.split(";", 1)[0].strip().lower()
    if base == JSON_MEDIA:
        return 0
    return 1 if base.endswith("+json") else OTHER_MEDIA_RANK


def _responses(
    description: Description,
    operation: JsonObject,
    produces: Sequence[str],
) -> dict[int, ResponseSpec]:
    """Every advertised response whose status is an integer."""
    return {
        code: _response(description, code, raw, produces)
        for code, raw in (
            (_status_code(status), raw)
            for status, raw in (operation.get("responses") or {}).items()
        )
        if code is not None
    }


def _status_code(status: JsonValue) -> int | None:
    try:
        return int(status)
    except (TypeError, ValueError):
        return None


def _check_path_params(path: str, params: Sequence[Param]) -> None:
    declared = {p.name for p in params if p.location == "path"}
    required = set(re.findall(r"\{([^{}]+)\}", path))
    missing = required - declared
    if missing:
        msg = "undeclared path parameter " + ", ".join(sorted(missing))
        raise UnsupportedError(msg)
