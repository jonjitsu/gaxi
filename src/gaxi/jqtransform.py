"""Apply ``--jq`` to a decoded JSON value and render the result."""

from __future__ import annotations

import importlib
import json
from typing import TYPE_CHECKING, Any, NoReturn, cast

from gaxi.document import CommaList, Document, Lines, Mapping, Node, Scalar, Table
from gaxi.encode import dumps_json, to_toon, yaml_value
from gaxi.errors import GaxiError, UsageError
from gaxi.invocation import JqRender, Outcome
from gaxi.naming import command
from gaxi.projection import observed_fields

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from types import ModuleType

    from gaxi.invocation import Invocation
    from gaxi.jsonshape import JsonValue


_INSTALL_HINT = "install the jq extra, for example: uv pip install 'gaxi[jq]'"
_INSTALL_COMMAND = "uv pip install 'gaxi[jq]'"
_PRINTABLE_MIN_CODE_POINT = 32
_DEL_CODE_POINT = 127


def reject_jq_with_fields(jq: str | None, fields: Sequence[str] | None) -> None:
    """Reject incompatible output options before any request is sent."""
    if jq is None:
        return
    if fields:
        msg = "--jq and --fields are mutually exclusive"
        raise UsageError(msg)


def reject_jq_on_command(jq: str | None, command: str | None) -> None:
    """``--jq`` applies only to API verb commands."""
    if jq is None:
        return
    if command in {"get", "post", "put", "patch", "delete"}:
        return
    msg = "--jq requires a successful JSON API response"
    label = "home" if command is None else command
    raise UsageError(
        msg,
        details=[("command", label)],
    )


def reject_jq_with_static_transport(
    jq: str | None,
    *,
    dry_run: bool,
    raw: bool,
    save: str | None,
) -> None:
    """Reject ``--jq`` paired with flags that skip a plain JSON API body on stdout."""
    if jq is None:
        return
    if dry_run:
        msg = "--jq cannot be used with --dry-run"
        raise UsageError(msg)
    if raw:
        msg = "--jq cannot be used with --raw"
        raise UsageError(msg)
    if save:
        msg = "--jq cannot be used with --save"
        raise UsageError(msg)


def reject_jq_with_transport(
    jq: str | None,
    *,
    dry_run: bool,
    raw: bool,
    save: str | None,
    batch: bool,
) -> None:
    """Reject ``--jq`` for transports that never emit a plain JSON API body."""
    reject_jq_with_static_transport(jq, dry_run=dry_run, raw=raw, save=save)
    if jq is None:
        return
    if batch:
        msg = "--jq cannot be used with --input-json batch requests"
        raise UsageError(msg)


def require_json_api_kind(
    inv: Invocation | None,
    jq: str | None,
    kind: str,
    *,
    status: int | None = None,
) -> None:
    """Require a successful JSON collection or object when ``--jq`` is set."""
    if jq is None:
        return
    if kind in {"collection", "object"}:
        return
    msg = "--jq requires a successful JSON API response"
    details: list[tuple[str, JsonValue]] = [("classification", kind)]
    help_commands: list[str] = []
    request = None
    if inv is not None:
        request = inv.request_line
        help_commands = _jq_inspect_help(inv, kind=kind)
    raise GaxiError(
        msg,
        status=status,
        request=request,
        details=details,
        help_commands=help_commands,
    )


def outcome_for_jq(inv: Invocation, expr: str, body: JsonValue) -> Outcome:
    """Transform one decoded API body with jq and build the output outcome."""
    value = apply_jq(expr, body, inv)
    return Outcome(jq_render=JqRender(value))


def apply_jq(expr: str, body: JsonValue, inv: Invocation | None = None) -> JsonValue:
    """Run one jq program on a JSON value and normalise zero/one/many results."""
    jq = _import_jq_module(inv)
    program = cast(
        "Any",
        _jq_call(
            "jq program could not be compiled",
            expr,
            inv,
            lambda: jq.compile(expr),
        ),
    )
    results = cast(
        "list[JsonValue]",
        _jq_call(
            "jq program failed",
            expr,
            inv,
            lambda: list(program.input_value(body).all()),
        ),
    )
    if len(results) == 1:
        return results[0]
    return results


def encode_jq_value(value: JsonValue, output_format: str) -> str:
    """Encode one jq-normalised JSON value for stdout."""
    if output_format == "json":
        return dumps_json(value)
    if output_format == "yaml":
        return yaml_value(value)
    if isinstance(value, dict) and not value:
        return "{}"
    return to_toon(json_value_document(value))


def json_value_document(value: JsonValue) -> Document:
    """Map one JSON value into a logical document for TOON encoding."""
    document = Document()
    if isinstance(value, dict):
        for key, child in value.items():
            document.add(str(key), _json_to_node(child))
        return document
    document.add("result", _json_to_node(value))
    return document


def _json_to_node(value: JsonValue) -> Node:
    if isinstance(value, dict):
        mapping = Mapping()
        for key, child in value.items():
            mapping.add(str(key), _json_to_node(child))
        return mapping
    if isinstance(value, list):
        return _json_array_node(value)
    return Scalar(value)


def _json_array_node(items: list[JsonValue]) -> Node:
    if (table := _uniform_flat_table(items)) is not None:
        return table
    if items and all(_is_scalar(item) for item in items):
        return CommaList(items)
    return Lines([_json_line(item) for item in items])


def _uniform_flat_table(items: list[JsonValue]) -> Table | None:
    if not _is_uniform_flat_object_array(items):
        return None
    fields = observed_fields(items)
    if not _fields_safe_for_toon_table(fields):
        return None
    rows = [_table_row(item, fields) for item in items if isinstance(item, dict)]
    return Table(fields, rows)


def _field_safe_for_toon_table(field: str) -> bool:
    if not field:
        return False
    for ch in field:
        code = ord(ch)
        if code < _PRINTABLE_MIN_CODE_POINT or code == _DEL_CODE_POINT or not ch.isprintable():
            return False
    return not any(ch in field for ch in ",{}\n\r")


def _fields_safe_for_toon_table(fields: Sequence[str]) -> bool:
    return bool(fields) and all(_field_safe_for_toon_table(field) for field in fields)


def _is_uniform_flat_object_array(items: list[JsonValue]) -> bool:
    if not items:
        return False
    return all(
        isinstance(item, dict) and all(_is_scalar(v) for v in item.values())
        for item in items
    )


def _is_scalar(value: JsonValue) -> bool:
    return value is None or isinstance(value, bool | int | float | str)


def _table_row(item: dict[str, JsonValue], fields: Sequence[str]) -> list[JsonValue]:
    return [_table_cell(item.get(field)) for field in fields]


def _table_cell(value: JsonValue) -> JsonValue:
    if _is_scalar(value):
        return value
    return _json_line(value)


def _json_line(value: JsonValue) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _jq_call(
    prefix: str,
    expr: str,
    inv: Invocation | None,
    action: Callable[[], object],
) -> object:
    try:
        return action()
    except Exception as exc:  # noqa: BLE001
        _raise_jq_error(prefix, expr, exc, inv)


def _jq_inspect_help(inv: Invocation | None, *, kind: str | None = None) -> list[str]:
    if inv is None:
        return [command("get", "/path", options=["--output", "json"])]
    if kind == "text":
        return [inv.planner.retry(["--raw"])]
    if kind == "binary":
        return [inv.planner.retry(["--save ./download.bin"])]
    return [inv.planner.retry(["--output", "json"])]


def _import_jq_module(inv: Invocation | None = None) -> ModuleType:
    request = inv.request_line if inv is not None else None
    try:
        module = importlib.import_module("jq")
    except Exception as exc:  # noqa: BLE001
        msg = "jq support is not installed"
        raise GaxiError(
            msg,
            request=request,
            details=[("install", _INSTALL_HINT), ("reason", str(exc))],
            help_commands=[_INSTALL_COMMAND],
        ) from None
    compile_fn = getattr(module, "compile", None)
    if not callable(compile_fn):
        msg = "jq support is not available"
        raise GaxiError(
            msg,
            request=request,
            details=[("install", _INSTALL_HINT), ("reason", "jq.compile is missing")],
            help_commands=[_INSTALL_COMMAND],
        ) from None
    return module


def _raise_jq_error(
    prefix: str,
    expr: str,
    exc: BaseException,
    inv: Invocation | None,
) -> NoReturn:
    msg = f"{prefix}: {exc}"
    raise GaxiError(
        msg,
        details=[("jq", expr), ("jq_error", str(exc))],
        request=inv.request_line if inv is not None else None,
        help_commands=_jq_inspect_help(inv),
    ) from None
