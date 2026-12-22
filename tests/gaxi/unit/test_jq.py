"""``--jq`` parsing, transformation, rendering, and validation."""

from __future__ import annotations

import json
import unittest
from types import ModuleType
from unittest.mock import patch

import pytest
import yaml

from gaxi import cli, jqtransform
from gaxi.encode import to_toon, yaml_value
from gaxi.errors import EXIT_FAILURE, EXIT_USAGE, GaxiError, UsageError
from gaxi.options import build_options
from tests.gaxi.support import json_response, response, run_cli

PULLS = [
    {"number": 41, "title": "Fix race", "state": "open"},
    {"number": 37, "title": "Update docs", "state": "open"},
]
ISSUE = {"id": 7, "number": 42, "title": "Bug", "state": "open"}


def _help_commands_from_toon(out: str) -> list[str]:
    lines = out.splitlines()
    commands: list[str] = []
    collecting = False
    for line in lines:
        if line.startswith("help["):
            collecting = True
            continue
        if collecting:
            if line.startswith("  - "):
                commands.append(line.removeprefix("  - "))
            elif line.strip():
                break
    return commands


def _assert_help_is_single_line_without_jq(out: str, *, count: int = 1) -> None:
    entries = _help_commands_from_toon(out)
    assert len(entries) == count
    for entry in entries:
        assert "\n" not in entry
        assert "--jq" not in entry


class ParseJqTest(unittest.TestCase):
    def test_jq_parses_inline_and_separate_values(self) -> None:
        inline = cli.parse(["get", "/x", "--jq=.number"]).options
        separate = cli.parse(["get", "/x", "--jq", ".number"]).options
        assert inline.output.jq == separate.output.jq == ".number"

    def test_an_empty_jq_expression_is_rejected(self) -> None:
        with pytest.raises(UsageError) as caught:
            cli.parse(["get", "/x", "--jq", ""])
        assert "non-empty expression" in caught.value.message
        with pytest.raises(UsageError):
            cli.parse(["get", "/x", "--jq="])

    def test_jq_and_fields_are_mutually_exclusive(self) -> None:
        with pytest.raises(UsageError) as caught:
            cli.parse(["get", "/x", "--jq", ".", "--fields", "title"])
        assert "mutually exclusive" in caught.value.message

    def test_build_options_rejects_jq_with_fields(self) -> None:
        with pytest.raises(UsageError):
            build_options({"jq": ".id", "fields": "title"})

    def test_static_transport_conflicts_fail_at_option_build(self) -> None:
        for values, fragment in (
            ({"jq": ".", "dry_run": True}, "dry-run"),
            ({"jq": ".", "raw": True}, "raw"),
            ({"jq": ".", "save": "x"}, "save"),
        ):
            with pytest.raises(UsageError) as caught:
                build_options(values)
            assert fragment in caught.value.message


class JqTransformUnitTest(unittest.TestCase):
    def test_json_value_document_maps_objects_at_the_root(self) -> None:
        document = jqtransform.json_value_document({"a": 1, "b": 2})
        assert to_toon(document) == "a: 1\nb: 2"

    def test_json_value_document_names_scalar_roots_result(self) -> None:
        document = jqtransform.json_value_document("ok")
        assert to_toon(document) == "result: ok"

    def test_uniform_flat_objects_become_a_table(self) -> None:
        value = [{"id": 1, "title": "a"}, {"id": 2, "title": "b"}]
        document = jqtransform.json_value_document(value)
        assert to_toon(document) == (
            "result[2]{id,title}:\n  1,a\n  2,b"
        )

    def test_scalar_arrays_become_compact_lists(self) -> None:
        document = jqtransform.json_value_document([1, 2, 3])
        assert to_toon(document) == "result[3]: 1, 2, 3"

    def test_an_empty_array_is_not_a_uniform_object_table(self) -> None:
        assert to_toon(jqtransform.json_value_document([])) == "result[0]:"

    def test_empty_root_object_renders_explicitly(self) -> None:
        assert jqtransform.encode_jq_value({}, "toon") == "{}"
        assert jqtransform.encode_jq_value({}, "yaml") == "{}"
        assert json.loads(jqtransform.encode_jq_value({}, "json")) == {}

    def test_empty_root_array_renders_explicitly_in_yaml(self) -> None:
        assert yaml_value([]) == "[]"
        assert yaml_value({}) == "{}"
        assert jqtransform.encode_jq_value([], "yaml") == "[]"

    def test_nested_empty_containers_render_explicitly(self) -> None:
        assert yaml_value({"empty": {}, "list": []}) == "empty: {}\nlist: []"
        toon = jqtransform.encode_jq_value({"empty": {}, "list": []}, "toon")
        assert "empty: {}" in toon
        assert "list[0]:" in toon

    def test_empty_dict_and_list_items_in_yaml_lists(self) -> None:
        assert yaml_value([{}, []]) == "- {}\n- []"
        assert yaml_value({"items": [{}, []]}) == "items:\n  - {}\n  - []"
        assert jqtransform.encode_jq_value([{}, []], "yaml") == "- {}\n- []"

    def test_yaml_special_keys_round_trip_as_strings(self) -> None:
        keys = {
            "&anchor": 1,
            "*alias": 2,
            "!!tag": 3,
            "|": 4,
            ">": 5,
            "%": 6,
            "@user": 7,
            "`cmd`": 8,
            "<<": 9,
            "0x1f": 10,
            ".inf": 11,
            "2020-01-01": 12,
            "\x7f": 13,
            "\u2028": 14,
            "\u2029": 15,
            "true": 16,
            "": 17,
            "safe_key": 18,
        }
        loaded = yaml.safe_load(jqtransform.encode_jq_value(keys, "yaml"))
        assert isinstance(loaded, dict)
        assert set(loaded) == set(keys)
        for key, expected in keys.items():
            assert loaded[key] == expected

    def test_yaml_keys_that_look_like_scalars_are_quoted(self) -> None:
        value = {"true": 1, "42": 2, "-": 3}
        rendered = jqtransform.encode_jq_value(value, "yaml")
        assert '"true": 1' in rendered
        assert '"42": 2' in rendered
        assert '"-": 3' in rendered

    def test_objects_without_fields_do_not_become_a_table(self) -> None:
        assert to_toon(jqtransform.json_value_document([{}, {}])) == (
            "result[2]:\n  - {}\n  - {}"
        )

    def test_comma_field_names_do_not_become_a_toon_table(self) -> None:
        value = [{"a,b": 1}, {"a,b": 2}]
        assert to_toon(jqtransform.json_value_document(value)) == (
            'result[2]:\n  - {"a,b":1}\n  - {"a,b":2}'
        )

    def test_unsafe_table_field_names_fall_back_to_json_lines(self) -> None:
        assert to_toon(jqtransform.json_value_document([{"a}": 1}])) == (
            'result[1]:\n  - {"a}":1}'
        )
        assert to_toon(jqtransform.json_value_document([{"": 1}])) == (
            'result[1]:\n  - {"":1}'
        )
        assert to_toon(jqtransform.json_value_document([{"a\nb": 1}])) == (
            'result[1]:\n  - {"a\\nb":1}'
        )
        assert to_toon(jqtransform.json_value_document([{"\x7f": 1}])) == (
            "result[1]:\n  - " + '{"\x7f":1}'
        )

    def test_mixed_arrays_become_json_lines(self) -> None:
        value = [{"a": 1}, [2, 3]]
        document = jqtransform.json_value_document(value)
        assert to_toon(document) == 'result[2]:\n  - {"a":1}\n  - [2,3]'

    def test_apply_jq_normalises_zero_and_many_results_to_arrays(self) -> None:
        body = {"items": [{"n": 1}, {"n": 2}]}
        assert jqtransform.apply_jq("empty", body) == []
        assert jqtransform.apply_jq(".items[].n", body) == [1, 2]

    def test_apply_jq_keeps_a_single_result_as_the_value(self) -> None:
        assert jqtransform.apply_jq(".number", ISSUE) == 42

    def test_compile_and_runtime_errors_are_structured(self) -> None:
        with pytest.raises(GaxiError) as caught:
            jqtransform.apply_jq("(", ISSUE)
        assert "could not be compiled" in caught.value.message
        assert caught.value.details
        assert "--jq" not in caught.value.help_commands[0]
        with pytest.raises(GaxiError) as caught:
            jqtransform.apply_jq(". + 1", "text")
        assert "failed" in caught.value.message
        assert "--jq" not in caught.value.help_commands[0]

    def test_non_value_error_compile_failures_are_structured(self) -> None:
        broken = ModuleType("jq")

        def broken_compile(_expr: str) -> None:
            raise RuntimeError("broken")

        broken.compile = broken_compile  # type: ignore[attr-defined]
        with (
            patch.object(jqtransform, "_import_jq_module", return_value=broken),
            pytest.raises(GaxiError) as caught,
        ):
            jqtransform.apply_jq(".", ISSUE)
        assert "could not be compiled" in caught.value.message
        assert "broken" in caught.value.details[1][1]

    def test_missing_binding_is_a_structured_install_error(self) -> None:
        with (
            patch.object(jqtransform, "_import_jq_module", side_effect=GaxiError("missing")),
            pytest.raises(GaxiError),
        ):
            jqtransform.apply_jq(".", ISSUE)

    def test_import_failure_from_missing_extra(self) -> None:
        with (
            patch(
                "gaxi.jqtransform.importlib.import_module",
                side_effect=ImportError("No module named 'jq'"),
            ),
            pytest.raises(GaxiError) as caught,
        ):
            jqtransform._import_jq_module()
        assert "not installed" in caught.value.message
        assert "gaxi[jq]" in caught.value.help_commands[0]

    def test_import_failure_includes_request_context_in_cli(self) -> None:
        with patch(
            "gaxi.jqtransform.importlib.import_module",
            side_effect=ImportError("No module named 'jq'"),
        ):
            code, out, _ = run_cli(
                ["get", "/repos/acme/widgets/pulls", "--jq", "."],
                responses=[json_response(PULLS)],
            )
        assert code == EXIT_FAILURE
        assert "request: GET /repos/acme/widgets/pulls" in out

    def test_import_failure_from_os_error(self) -> None:
        with (
            patch(
                "gaxi.jqtransform.importlib.import_module",
                side_effect=OSError("libjq missing"),
            ),
            pytest.raises(GaxiError) as caught,
        ):
            jqtransform._import_jq_module()
        assert "not installed" in caught.value.message

    def test_import_failure_from_unexpected_errors(self) -> None:
        with (
            patch(
                "gaxi.jqtransform.importlib.import_module",
                side_effect=RuntimeError("broken loader"),
            ),
            pytest.raises(GaxiError) as caught,
        ):
            jqtransform._import_jq_module()
        assert "not installed" in caught.value.message

    def test_a_module_without_compile_is_rejected(self) -> None:
        broken = ModuleType("jq")
        with (
            patch(
                "gaxi.jqtransform.importlib.import_module",
                return_value=broken,
            ),
            pytest.raises(GaxiError) as caught,
        ):
            jqtransform._import_jq_module()
        assert "not available" in caught.value.message

    def test_nested_objects_and_non_scalar_table_cells(self) -> None:
        value = {
            "outer": {"inner": 1},
            "rows": [{"tag": {"k": 1}}],
        }
        toon = jqtransform.encode_jq_value(value, "toon")
        assert "outer:" in toon
        assert "inner: 1" in toon
        mixed_rows = [{"a": 1, "b": {"x": 2}}]
        assert to_toon(jqtransform.json_value_document(mixed_rows)) == (
            'result[1]:\n  - {"a":1,"b":{"x":2}}'
        )
        assert jqtransform._table_cell({"x": 1}) == '{"x":1}'

    def test_encode_jq_value_supports_all_formats(self) -> None:
        value = {"x": 1}
        assert json.loads(jqtransform.encode_jq_value(value, "json")) == value
        assert jqtransform.encode_jq_value(value, "yaml") == "x: 1"
        assert jqtransform.encode_jq_value(value, "toon") == "x: 1"


class JqCliTest(unittest.TestCase):
    def test_jq_filters_a_collection_in_each_output_format(self) -> None:
        _, toon, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "--jq", "[.[].number]"],
            responses=[json_response(PULLS)],
        )
        assert toon.strip() == "result[2]: 41, 37"
        _, json_out, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "--jq", "[.[].number]", "--output", "json"],
            responses=[json_response(PULLS)],
        )
        assert json.loads(json_out) == [41, 37]
        _, yaml_out, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "--jq", "[.[].number]", "--output", "yaml"],
            responses=[json_response(PULLS)],
        )
        assert yaml_out.strip() == "- 41\n- 37"

    def test_jq_object_projection_skips_default_table_projection(self) -> None:
        _, out, _ = run_cli(
            ["get", "/repos/acme/widgets/issues/42", "--jq", "{n: .number, t: .title}"],
            responses=[json_response(ISSUE)],
        )
        assert out.strip() == "n: 42\nt: Bug"

    def test_jq_zero_results_renders_an_empty_array(self) -> None:
        _, json_out, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "--jq", "empty", "--output", "json"],
            responses=[json_response(PULLS)],
        )
        assert json.loads(json_out) == []

    def test_api_errors_are_not_transformed(self) -> None:
        failure = json_response({"message": "missing"}, status=404)
        _, out, _ = run_cli(
            ["get", "/repos/acme/widgets/issues/999", "--jq", ".message"],
            responses=[failure],
        )
        assert "  message: missing" in out
        assert "  status: 404" in out

    def test_api_errors_with_json_output_are_not_transformed(self) -> None:
        failure = json_response({"message": "missing"}, status=404)
        _, out, _ = run_cli(
            [
                "get",
                "/repos/acme/widgets/issues/999",
                "--jq",
                ".message",
                "--output",
                "json",
            ],
            responses=[failure],
        )
        assert "message" in out
        assert "404" in out
        payload = json.loads(out)
        assert payload["error"]["message"] == "missing"
        assert payload["error"]["status"] == 404

    def test_non_json_success_rejects_jq_with_request_context(self) -> None:
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "--jq", "."],
            responses=[response(204, b"", media_type="text/plain")],
        )
        assert code == EXIT_FAILURE
        assert "requires a successful JSON API response" in out
        assert "request: GET /repos/acme/widgets/pulls" in out
        assert "status: 204" in out
        _assert_help_is_single_line_without_jq(out)
        assert any("--output json" in entry for entry in _help_commands_from_toon(out))

    def test_text_responses_reject_jq(self) -> None:
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "--jq", "."],
            responses=[response(200, "hello", media_type="text/plain")],
        )
        assert code == EXIT_FAILURE
        assert "classification: text" in out
        _assert_help_is_single_line_without_jq(out, count=1)
        assert any("--raw" in entry for entry in _help_commands_from_toon(out))

    def test_binary_responses_reject_jq_with_save_help(self) -> None:
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "--jq", "."],
            responses=[response(200, b"\x00\xff", media_type="application/octet-stream")],
        )
        assert code == EXIT_FAILURE
        assert "classification: binary" in out
        _assert_help_is_single_line_without_jq(out, count=1)
        assert any("--save ./download.bin" in entry for entry in _help_commands_from_toon(out))

    def test_non_api_commands_reject_jq(self) -> None:
        code, out, _ = run_cli(["context", "--jq", "."])
        assert code == EXIT_USAGE
        assert "requires a successful JSON API response" in out

    def test_jq_with_help_is_not_rejected_before_help(self) -> None:
        code, out, _ = run_cli(["get", "--help", "--jq", "."])
        assert code == 0
        assert "get" in out.lower()

    def test_jq_on_home_is_rejected(self) -> None:
        code, out, _ = run_cli(["--jq", "."])
        assert code == EXIT_USAGE
        assert "requires a successful JSON API response" in out
        assert "command: home" in out

    def test_dry_run_save_and_raw_reject_jq_before_execution(self) -> None:
        for argv, fragment in (
            (["get", "/repos/acme/widgets/pulls", "--jq", ".", "--dry-run"], "dry-run"),
            (["get", "/repos/acme/widgets/pulls", "--jq", ".", "--raw"], "raw"),
            (["get", "/repos/acme/widgets/pulls", "--jq", ".", "--save", "x"], "save"),
        ):
            code, out, _ = run_cli(argv, responses=[json_response(PULLS)])
            assert code == EXIT_USAGE, argv
            assert fragment in out

    def test_batch_requests_reject_jq(self) -> None:
        code, out, _ = run_cli(
            [
                "post",
                "/repos/acme/widgets/issues",
                "--input-json",
                '[{"title":"a"}]',
                "--jq",
                ".",
            ],
            responses=[json_response(ISSUE)],
        )
        assert code == EXIT_USAGE
        assert "batch" in out

    def test_jq_compile_errors_suggest_inspecting_without_jq(self) -> None:
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "--jq", "("],
            responses=[json_response(PULLS)],
        )
        assert code == EXIT_FAILURE
        assert "could not be compiled" in out
        assert "request: GET /repos/acme/widgets/pulls" in out
        _assert_help_is_single_line_without_jq(out, count=1)
        assert any("--output json" in entry for entry in _help_commands_from_toon(out))

    def test_multiline_jq_errors_keep_single_line_help(self) -> None:
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "--jq", ".\n+ 1"],
            responses=[json_response(PULLS)],
        )
        assert code == EXIT_FAILURE
        assert "jq_error" in out
        assert "\n" in out
        _assert_help_is_single_line_without_jq(out, count=1)

    def test_jq_runtime_errors_are_structured(self) -> None:
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "--jq", ". + 1"],
            responses=[json_response(PULLS)],
        )
        assert code == EXIT_FAILURE
        assert "failed" in out
        _assert_help_is_single_line_without_jq(out, count=1)

    def test_redaction_applies_to_jq_output(self) -> None:
        token = "secret-token"  # noqa: S105
        env = {"GITEA_SERVER": "https://gitea.example.com", "GITEA_TOKEN": token}
        payload = {"value": token}
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "--jq", ".value", "--output", "json"],
            env=env,
            responses=[json_response(payload)],
        )
        assert code == 0
        assert token not in out
        assert "<redacted>" in out

    def test_jq_is_not_imported_without_the_flag(self) -> None:
        with patch("gaxi.jqtransform.importlib.import_module") as imported:
            run_cli(["get", "/repos/acme/widgets/pulls"], responses=[json_response(PULLS)])
        imported.assert_not_called()


class JqRejectHelpersTest(unittest.TestCase):
    def test_require_json_api_kind_covers_unsupported_classifications(self) -> None:
        jqtransform.require_json_api_kind(None, None, "status")
        with pytest.raises(GaxiError):
            jqtransform.require_json_api_kind(None, ".", "status")

    def test_reject_jq_on_command_allows_verbs(self) -> None:
        jqtransform.reject_jq_on_command(".", "get")

    def test_reject_jq_on_command_reports_home(self) -> None:
        with pytest.raises(UsageError) as caught:
            jqtransform.reject_jq_on_command(".", None)
        assert caught.value.details[0] == ("command", "home")

    def test_reject_helpers_ignore_absent_jq(self) -> None:
        jqtransform.reject_jq_on_command(None, "context")
        jqtransform.reject_jq_with_transport(
            None, dry_run=True, raw=True, save="x", batch=True,
        )
        jqtransform.reject_jq_with_fields(None, ("a",))
