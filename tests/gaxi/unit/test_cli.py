"""Golden output contracts for the command surface."""

import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from gaxi import cli
from gaxi.document import Document
from gaxi.invocation import Outcome
from gaxi.repo_context import RepositoryContext
from gaxi.transport import Transport
from tests.gaxi import support
from tests.gaxi.fixtures import DOCUMENT, document_with_labels
from tests.gaxi.openapi3_fixtures import OPENAPI3_DOCUMENT
from tests.gaxi.support import json_response, response, run_cli

PULLS = [
    {"number": 41, "title": "Fix race", "state": "open", "merged": False,
     "updated_at": "2026-08-29T18:12:00Z", "body": "b"},
    {"number": 37, "title": "Update docs", "state": "open", "merged": False,
     "updated_at": "2026-08-28T09:31:00Z", "body": "b"},
]
# Fields the issue projection drops, including the ones an actions-run poller reads.
RUN = {
    "id": 9,
    "number": 9,
    "title": "CI",
    "state": "open",
    "updated_at": "2026-08-29T18:12:00Z",
    "status": "completed",
    "conclusion": "success " + "z" * 200,
    "html_url": "https://gitea.example/run/9",
    "actor": {"login": "alice"},
}


class CollectionTest(unittest.TestCase):
    def test_aggregate_precedes_a_named_typed_table(self) -> None:
        code, out, session = run_cli(
            ["get", "/repos/acme/widgets/pulls", "state=open"],
            responses=[json_response(PULLS, headers={"X-Total-Count": "17"})])
        assert code == 0
        assert out.splitlines()[:5] == [
            "count: 2 of 17 total",
            "page: 1",
            "pull_requests[2]{number,title,state,merged}:",
            "  41,Fix race,open,false",
            "  37,Update docs,open,false",
        ]
        assert "omitted[2]: updated_at, body" in out
        assert "- gaxi get /repos/acme/widgets/pulls/<number>" in out
        assert session.requests == 1

    def test_default_page_and_limit_are_sent(self) -> None:
        _, _, session = run_cli(["get", "/repos/acme/widgets/pulls"],
                                responses=[json_response(PULLS)])
        assert "page=1&limit=20" in support.recorded(session)[0]["url"]

    def test_unknown_total_is_named_not_guessed(self) -> None:
        _, out, _ = run_cli(["get", "/repos/acme/widgets/pulls"],
                            responses=[json_response(PULLS)])
        assert out.splitlines()[:3] == ["count: 2", "total: unknown", "page: 1"]

    def test_empty_collection_is_definitive(self) -> None:
        code, out, _ = run_cli(["get", "/repos/acme/widgets/issues"],
                               responses=[json_response([])])
        assert code == 0
        assert out.splitlines()[0] == "count: 0"
        assert out.splitlines()[1] == "issues[0]{id,number,title,state}:"

    def test_next_page_help_when_a_full_page_returns(self) -> None:
        rows = [dict(PULLS[0], number=n) for n in range(20)]
        _, out, _ = run_cli(["get", "/repos/acme/widgets/pulls", "state=open"],
                            responses=[json_response(rows, headers={"X-Total-Count": "83"})])
        assert "- gaxi get /repos/acme/widgets/pulls state=open page=2 limit=20" in out

    def test_wrapped_collection_is_recognised(self) -> None:
        payload = {"ok": True, "data": [{"id": 1, "name": "widgets", "status": "ready"}]}
        _, out, _ = run_cli(["get", "/repos/search", "q=widget"],
                            responses=[json_response(payload)])
        assert "repositories[1]{" in out

    def test_json_is_the_body_and_yaml_keeps_the_logical_result(self) -> None:
        headers = {"X-Total-Count": "2"}
        _, toon, _ = run_cli(["get", "/repos/acme/widgets/pulls"],
                             responses=[json_response(PULLS, headers=headers)])
        _, text, _ = run_cli(["get", "/repos/acme/widgets/pulls", "--output", "json"],
                             responses=[json_response(PULLS, headers=headers)])
        _, yaml_text, _ = run_cli(["get", "/repos/acme/widgets/pulls", "--output", "yaml"],
                                  responses=[json_response(PULLS, headers=headers)])
        assert json.loads(text) == PULLS
        assert "count: 2 of 2 total" in toon
        assert "omitted[2]: updated_at, body" in toon
        assert "count: 2" in yaml_text
        assert 'title: "Fix race"' in yaml_text
        assert "omitted:" in yaml_text
        assert "body: b" not in yaml_text


class ProjectionTest(unittest.TestCase):
    def test_fields_replace_the_projection_in_caller_order(self) -> None:
        _, out, _ = run_cli(["get", "/repos/acme/widgets/pulls", "--fields", "title,number"],
                            responses=[json_response(PULLS)])
        assert "pull_requests[2]{title,number}:" in out
        assert "  Fix race,41" in out

    def test_unknown_field_is_a_validation_failure(self) -> None:
        code, out, _ = run_cli(["get", "/repos/acme/widgets/pulls", "--fields", "nope"],
                               responses=[json_response(PULLS)])
        assert code == 2
        assert "no response field named nope" in out

    def test_a_synonym_unknown_field_suggests_the_response_name(self) -> None:
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/issues", "--fields", "index,title"],
            responses=[json_response([{"number": 1, "title": "Fix"}])],
        )
        assert code == 2
        assert "did_you_mean: number" in out
        assert "number, id, title" in out

    def test_login_on_issue_fields_does_not_suggest_assignee(self) -> None:
        issue = {
            "number": 1,
            "title": "Fix",
            "user": {"login": "alice"},
            "assignee": {"login": "bob"},
        }
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/issues", "--fields", "login,title"],
            responses=[json_response([issue])],
        )
        assert code == 2
        assert "did_you_mean" not in out

    def test_dotted_paths_select_nested_scalars(self) -> None:
        rows = [{"id": 3, "user": {"login": "alice"}, "created_at": "t", "body": "hi"}]
        _, out, _ = run_cli(["get", "/repos/acme/widgets/issues/42/comments",
                             "--fields", "id,user.login"],
                            responses=[json_response(rows)])
        assert "comments[1]{id,user.login}:" in out
        assert "  3,alice" in out
        assert "omitted[2]: created_at, body" in out

    def test_omitted_fields_are_not_reported_when_everything_is_projected(self) -> None:
        _, out, _ = run_cli(["get", "/repos/acme/widgets/issues/42/comments"],
                            responses=[json_response([
                                {"id": 3, "user": {"login": "alice"}, "body": "Ship it",
                                 "created_at": "2026-08-29T18:12:00Z"},
                            ])])
        assert "omitted[" not in out

    def test_detail_omission_lists_fields_not_in_projection(self) -> None:
        _, out, _ = run_cli(
            ["get", "/repos/acme/widgets/issues/42",
             "--fields", "number,body"],
            responses=[json_response({"number": 42, "body": "b", "title": "Fix"})],
        )
        assert "omitted[1]: title" in out
        assert "--fields number,body,title" not in out

    def test_comment_default_projection_includes_body(self) -> None:
        rows = [{"id": 3, "user": {"login": "alice"}, "body": "Ship it",
                 "created_at": "2026-08-29T18:12:00Z"}]
        _, out, _ = run_cli(["get", "/repos/acme/widgets/issues/42/comments"],
                            responses=[json_response(rows)])
        assert "comments[1]{id,user.login,body,created_at}:" in out
        assert "  3,alice,Ship it,2026-08-29T18:12:00Z" in out

    def test_comment_default_projection_truncates_body(self) -> None:
        long_body = "The deployment began failing after the runner upgrade " + "z" * 200
        rows = [{"id": 3, "user": {"login": "alice"}, "body": long_body,
                 "created_at": "2026-08-29T18:12:00Z"}]
        _, out, _ = run_cli(["get", "/repos/acme/widgets/issues/42/comments"],
                            responses=[json_response(rows)])
        assert "comments[1]{id,user.login,body,created_at}:" in out
        assert "truncated[1]{row,field,characters}:" in out
        assert f"  1,body,{len(long_body)}" in out
        assert "--fields id,user.login,body,created_at --full" in out

    def test_empty_comment_collection_keeps_default_projection(self) -> None:
        code, out, _ = run_cli(["get", "/repos/acme/widgets/issues/42/comments"],
                               responses=[json_response([])])
        assert code == 0
        assert out.splitlines()[0] == "count: 0"
        assert out.splitlines()[1] == "comments[0]{id,user.login,body,created_at}:"

    def test_label_default_projection_includes_exclusive(self) -> None:
        rows = [{"id": 7, "name": "bug", "color": "d73a4a", "exclusive": True}]
        _, out, _ = run_cli(["get", "/repos/acme/widgets/labels"],
                            responses=[json_response(rows)],
                            document=document_with_labels())
        assert "labels[1]{id,name,color,exclusive}:" in out
        assert "  7,bug,d73a4a,true" in out

    def test_empty_label_collection_is_definitive(self) -> None:
        code, out, _ = run_cli(["get", "/repos/acme/widgets/labels"],
                               responses=[json_response([])],
                               document=document_with_labels())
        assert code == 0
        assert out.splitlines()[0] == "count: 0"
        assert out.splitlines()[1] == "labels[0]{id,name,color,exclusive}:"

    def test_absent_optional_field_emits_null(self) -> None:
        rows = [{"number": 41, "title": "Fix race"}]
        _, out, _ = run_cli(["get", "/repos/acme/widgets/pulls", "--fields", "number,state"],
                            responses=[json_response(rows)])
        assert "  41,null" in out


class JsonOutputTest(unittest.TestCase):
    """`--output json` is the API body; the default format still projects."""

    PATH = "/repos/acme/widgets/issues/42"

    def test_json_equals_the_full_body(self) -> None:
        code, out, _ = run_cli(
            ["get", self.PATH, "--output", "json"],
            responses=[json_response(RUN)],
        )
        assert code == 0
        assert json.loads(out) == RUN

    def test_default_output_still_projects(self) -> None:
        code, out, _ = run_cli(["get", self.PATH], responses=[json_response(RUN)])
        assert code == 0
        assert "issue:" in out
        assert "  number: 9" in out
        assert "  title: CI" in out
        assert "  id: 9" in out
        assert "  status:" not in out
        assert "omitted[5]: updated_at, status, conclusion, html_url, actor" in out
        assert "completed" not in out
        assert "alice" not in out

    def test_json_fields_returns_only_those_fields(self) -> None:
        code, out, _ = run_cli(
            ["get", self.PATH, "--output", "json", "--fields", "id,status"],
            responses=[json_response(RUN)],
        )
        assert code == 0
        assert json.loads(out) == {"id": 9, "status": "completed"}

    def test_json_fields_limits_each_collection_item(self) -> None:
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "--output", "json",
             "--fields", "number,body"],
            responses=[json_response(PULLS)],
        )
        assert code == 0
        assert json.loads(out) == [{"number": 41, "body": "b"}, {"number": 37, "body": "b"}]

    def test_json_batch_returns_the_full_items(self) -> None:
        created = [dict(RUN, number=1), dict(RUN, number=2)]
        code, out, _ = run_cli(
            ["post", "/repos/acme/widgets/issues", "--output", "json",
             "--input-json", '[{"title":"a"},{"title":"b"}]'],
            responses=[json_response(item, status=201) for item in created],
        )
        assert code == 0
        assert json.loads(out) == created

    def test_yaml_still_projects(self) -> None:
        _, out, _ = run_cli(
            ["get", self.PATH, "--output", "yaml"],
            responses=[json_response(RUN)],
        )
        assert "number: 9" in out
        assert "omitted:" in out
        assert "completed" not in out
        assert "alice" not in out


class TruncationTest(unittest.TestCase):
    LONG = "The deployment began failing after the runner upgrade " + "z" * 200

    def test_truncation_adds_metadata_and_an_executable_suggestion(self) -> None:
        _, out, _ = run_cli(["get", "/repos/acme/widgets/issues/42",
                             "--fields", "number,body"],
                            responses=[json_response({"number": 42, "body": self.LONG})])
        lines = out.splitlines()
        assert lines[2].endswith('…"')
        assert len(_quoted(lines[2])) == 160
        assert "truncated[1]{field,characters}:" in out
        assert f"  body,{len(self.LONG)}" in out
        assert "--fields number,body --full" in out

    def test_full_disables_truncation_without_adding_fields(self) -> None:
        _, out, _ = run_cli(["get", "/repos/acme/widgets/issues/42",
                             "--fields", "number,body", "--full"],
                            responses=[json_response({"number": 42, "body": self.LONG,
                                                      "title": "t"})])
        assert self.LONG in out
        assert "truncated[" not in out
        assert "omitted[1]: title" in out
        assert "  title:" not in out

    def test_collection_truncation_identifies_the_row(self) -> None:
        rows = [dict(PULLS[0]), dict(PULLS[1], body=self.LONG)]
        _, out, _ = run_cli(["get", "/repos/acme/widgets/pulls", "--fields", "number,body"],
                            responses=[json_response(rows)])
        assert "truncated[1]{row,field,characters}:" in out
        assert f"  2,body,{len(self.LONG)}" in out


class MutationTest(unittest.TestCase):
    def test_destructive_mutation_requires_yes_every_time(self) -> None:
        code, out, session = run_cli(["delete", "/repos/acme/widgets/issues/comments/17"])
        assert code == 1
        assert "requires --yes" in out
        assert "- gaxi delete /repos/acme/widgets/issues/comments/17 --yes" in out
        assert support.recorded(session) == []

    def test_acknowledged_delete_reports_a_status_result(self) -> None:
        code, out, _ = run_cli(["delete", "/repos/acme/widgets/issues/comments/17", "--yes"],
                               responses=[response(204, b"", media_type="")])
        assert code == 0
        assert "result:\n  status: 204\n  outcome: completed" in out

    def test_unknown_semantics_need_allow_unknown_not_yes(self) -> None:
        with tempfile.NamedTemporaryFile(suffix=".zip") as handle:
            argv = ["post", "/repos/acme/widgets/releases/3/assets",
                    f"attachment=@{handle.name}"]
            code, out, session = run_cli([*argv, "--yes"])
            assert code == 1
            assert "requires --allow-unknown" in out
            assert support.recorded(session) == []
            code, out, session = run_cli([*argv, "--allow-unknown"],
                                         responses=[json_response({"id": 5}, status=201)])
            assert code == 0

    def test_known_mutation_executes_without_acknowledgement(self) -> None:
        code, out, session = run_cli(
            ["post", "/repos/acme/widgets/issues", "title=Broken deployment"],
            responses=[json_response({"id": 999, "number": 42, "title": "Broken deployment",
                                      "state": "open", "updated_at": "t"}, status=201)])
        assert code == 0
        assert "issue:" in out
        assert "- gaxi get /repos/acme/widgets/issues/42" in out
        assert json.loads(support.recorded(session)[0]["body"]) == {"title": "Broken deployment"}

    def test_issue_dependency_defaults_owner_and_repo_from_path(self) -> None:
        code, _out, session = run_cli(
            [
                "post",
                "/repos/acme/widgets/issues/23/dependencies",
                "index=22",
            ],
            responses=[json_response(
                {"number": 23, "title": "Blocked", "state": "open", "updated_at": "t"},
                status=201,
            )],
        )
        assert code == 0
        body = json.loads(support.recorded(session)[0]["body"])
        assert body == {"index": 22, "owner": "acme", "repo": "widgets"}

    def test_issue_dependency_executes_without_acknowledgement(self) -> None:
        code, out, session = run_cli(
            ["post", "/repos/acme/widgets/issues/23/dependencies", "index=22"],
            responses=[json_response(
                {"number": 23, "title": "Blocked", "state": "open", "updated_at": "t"},
                status=201,
            )],
        )
        assert code == 0
        assert "issue:" in out
        assert support.recorded(session)

    def test_dry_run_sends_nothing_and_shows_context(self) -> None:
        code, out, session = run_cli(
            ["delete", "/repos/acme/widgets/issues/comments/17", "--yes", "--dry-run"])
        assert code == 0
        assert support.recorded(session) == []
        assert "  sent: false" in out
        assert "  confirmation: required" in out
        assert "  server_source: repository remote origin" in out
        assert "  repository: acme/widgets" in out


class TransportModeTest(unittest.TestCase):
    def test_text_is_structured_and_truncated(self) -> None:
        body = "diff --git a/x b/x\n" + "q" * 400
        code, out, _ = run_cli(["get", "/repos/acme/widgets/pulls/42.diff"],
                               responses=[response(200, body, media_type="text/plain")])
        assert code == 0
        assert "content:\n  media_type: text/plain" in out
        assert f"  size: {len(body)}" in out
        assert "  truncated: true" in out
        assert "- gaxi get /repos/acme/widgets/pulls/42.diff --raw" in out

    def test_raw_writes_the_exact_body_without_help(self) -> None:
        body = "diff --git a/x b/x\n"
        code, out, _ = run_cli(["get", "/repos/acme/widgets/pulls/42.diff", "--raw"],
                               responses=[response(200, body, media_type="text/plain")])
        assert code == 0
        assert out == body

    def test_advertised_binary_requires_save_or_raw_before_the_request(self) -> None:
        code, out, session = run_cli(["get", "/repos/acme/widgets/archive/main.zip"])
        assert code == 2
        assert "returns a binary response" in out
        assert support.recorded(session) == []

    def test_save_writes_atomically_and_prints_a_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "artifact.zip")
            code, out, _ = run_cli(
                ["get", "/repos/acme/widgets/archive/main.zip", "--save", path],
                responses=[response(200, b"PK\x03\x04payload",
                                    media_type="application/zip")])
            assert code == 0
            assert "file:" in out
            assert "  size: 11" in out
            assert "  media_type: application/zip" in out
            assert Path(path).is_file()
            assert [entry.name for entry in Path(directory).iterdir()] == ["artifact.zip"]

            code, out, _ = run_cli(
                ["get", "/repos/acme/widgets/archive/main.zip", "--save", path],
                responses=[response(200, b"other", media_type="application/zip")])
            assert code == 1
            assert "already exists" in out
            assert Path(path).read_bytes() == b"PK\x03\x04payload"

    def test_undocumented_binary_response_is_a_structured_error(self) -> None:
        code, out, _ = run_cli(["get", "/repos/acme/widgets/pulls/42"],
                               responses=[response(200, b"\x00\x01",
                                                   media_type="application/octet-stream")])
        assert code == 1
        assert "undocumented binary response" in out
        assert "--save" in out


class FailureTest(unittest.TestCase):
    def test_http_failure_is_structured_on_stdout(self) -> None:
        code, out, _ = run_cli(["get", "/repos/acme/widgets/issues/999"],
                               responses=[json_response({"message": "issue does not exist"},
                                                        status=404)])
        assert code == 1
        assert out.splitlines()[:4] == [
            "error:",
            "  message: issue does not exist",
            "  status: 404",
            "  request: GET /repos/acme/widgets/issues/999",
        ]
        assert "- gaxi get /repos/acme/widgets/issues" in out

    def test_authentication_failure_suggests_origin_scoped_setup(self) -> None:
        code, out, _ = run_cli(["get", "/user"],
                               responses=[json_response({"message": "token required"},
                                                        status=401)])
        assert code == 1
        assert "- gaxi auth add https://gitea.example.com" in out

    def test_forbidden_with_a_credential_names_the_source_and_identity(self) -> None:
        code, out, _ = run_cli(
            ["post", "/repos/acme/widgets/issues", "title=bug"],
            responses=[json_response(
                {"message": "user should have a permission to write to a repo"},
                status=403,
            )],
            env={"GITEA_SERVER": support.ORIGIN, "GITEA_TOKEN": "secret-token"},
        )
        assert code == 1
        assert "  status: 403" in out
        assert "  credential: environment" in out
        assert "- gaxi get /user --fields login" in out
        assert "auth add" not in out

    def test_forbidden_without_a_credential_suggests_origin_scoped_setup(self) -> None:
        code, out, _ = run_cli(
            ["post", "/repos/acme/widgets/issues", "title=bug"],
            responses=[json_response(
                {"message": "user should have a permission to write to a repo"},
                status=403,
            )],
        )
        assert code == 1
        assert "- gaxi auth add https://gitea.example.com" in out
        assert "credential:" not in out

    def test_unknown_command_exits_two(self) -> None:
        code, out, _ = run_cli(["frobnicate"])
        assert code == 2
        assert "unknown command frobnicate" in out

    def test_unknown_option_is_never_ignored(self) -> None:
        code, out, _ = run_cli(["get", "/user", "--invented"])
        assert code == 2
        assert "unknown option --invented" in out

    def test_path_must_be_api_relative(self) -> None:
        code, out, _ = run_cli(["get", "repos/acme/widgets/pulls"])
        assert code == 2
        assert "must begin with '/'" in out

    def test_ambiguous_resolution_sends_no_request(self) -> None:
        code, out, session = run_cli(["get", "/org/acme/widgets"])
        assert code == 1
        assert "2 capabilities match GET /org/acme/widgets" in out
        assert support.recorded(session) == []

    def test_selector_resolves_an_ambiguous_request(self) -> None:
        code, out, _ = run_cli(["get", "/org/acme/widgets",
                                "--as", "get:/org/{owner}/widgets"],
                               responses=[json_response([{"id": 1, "name": "a",
                                                          "status": "ready"}])])
        assert code == 0
        assert "widgets[1]{id,name,status" in out


class NoHelpTest(unittest.TestCase):
    def test_no_help_flag_omits_suggestions_from_success_output(self) -> None:
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/pulls", "state=open", "--no-help"],
            responses=[json_response(PULLS, headers={"X-Total-Count": "17"})],
        )
        assert code == 0
        assert "pull_requests[2]" in out
        assert "help[" not in out

    def test_no_help_env_omits_suggestions_from_error_output(self) -> None:
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/issues/999"],
            responses=[json_response({"message": "issue does not exist"}, status=404)],
            env={"GAXI_NO_HELP": "1"},
        )
        assert code == 1
        assert "error:" in out
        assert "help[" not in out

    def test_no_help_does_not_remove_root_help_document_suggestions(self) -> None:
        code, out, _ = run_cli(["--help", "--no-help"])
        assert code == 0
        assert "help[" in out

    def test_no_help_flag_omits_suggestions_from_home_output(self) -> None:
        code, out, _ = run_cli(
            ["--no-help"],
            responses=[json_response([], headers={"X-Total-Count": "12"}),
                       json_response([], headers={"X-Total-Count": "3"})],
        )
        assert code == 0
        assert "  repository: acme/widgets" in out
        assert "help[" not in out

    def test_error_output_honours_output_format(self) -> None:
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/issues/999", "--output", "json"],
            responses=[json_response({"message": "issue does not exist"}, status=404)],
        )
        assert code == 1
        payload = json.loads(out)
        assert payload["error"]["message"] == "issue does not exist"
        assert payload["error"]["status"] == 404


class TimeoutTest(unittest.TestCase):
    def test_timeout_reaches_transport_when_main_builds_session(self) -> None:
        timeouts: list[int] = []
        real_init = Transport.__init__

        def spy_init(transport: Transport, timeout: int = 30) -> None:
            timeouts.append(timeout)
            real_init(transport, timeout)

        with (
            patch.object(Transport, "__init__", spy_init),
            patch.object(cli, "dispatch", return_value=Outcome(document=Document())),
        ):
            stream = io.StringIO()
            code = cli.main(
                ["get", "/repos/a/b/pulls", "--timeout", "5", "--server", support.ORIGIN],
                stdout=stream,
            )
        assert code == 0
        assert timeouts == [5]


class SurfaceTest(unittest.TestCase):
    def test_home_shows_live_state_not_usage(self) -> None:
        code, out, _session = run_cli(
            [], responses=[json_response([], headers={"X-Total-Count": "12"}),
                           json_response([], headers={"X-Total-Count": "3"})])
        assert code == 0
        assert "  repository: acme/widgets" in out
        assert "  open_issues: 12" in out
        assert "  open_pulls: 3" in out
        assert "- gaxi get /repos/acme/widgets/issues state=open" in out
        assert "usage" not in out

    def test_help_is_available_and_describes_real_flags(self) -> None:
        code, out, _ = run_cli(["get", "--help"])
        assert code == 0
        assert "  usage: gaxi get /path [name=value ...] [options]" in out
        assert "--allow-unknown" in out
        assert "--no-help" in out
        assert "examples[2]:" in out

    def test_capabilities_defaults_to_a_bounded_list(self) -> None:
        code, out, _ = run_cli(["capabilities"])
        assert code == 0
        assert out.splitlines()[0] == "count: 20 of 20 total"
        assert "capabilities[20]{method,path,summary,effect}:" in out

    def test_capability_reports_policy_provenance(self) -> None:
        code, out, _ = run_cli(["capability", "get:/repos/{owner}/{repo}/pulls"])
        assert code == 0
        assert "policy[6]{property,value,source}:" in out
        assert "  entity,pull_requests,builtin" in out

    def test_capability_resolves_an_openapi3_response_entity(self) -> None:
        code, out, _ = run_cli(["capability", "post:/repos/{owner}/{repo}/projects"],
                               document=OPENAPI3_DOCUMENT)
        assert code == 0
        assert "  title,body,string,true" in out
        assert "  201,object,Project" in out
        assert "entity_fields[3]{name,type,projected}:" in out
        assert "  id,integer,true" in out
        assert "  title,string,true" in out
        assert "  state,string,true" in out

    def test_capability_resolves_an_openapi3_column_entity(self) -> None:
        code, out, _ = run_cli(
            ["capability", "post:/repos/{owner}/{repo}/projects/{id}/columns"],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 0
        assert "  201,object,ProjectColumn" in out
        assert "entity_fields[2]{name,type,projected}:" in out

    def test_skill_is_generated_without_credentials(self) -> None:
        code, out, _ = run_cli(["skill"], env={"GITEA_SERVER": support.ORIGIN,
                                               "GITEA_TOKEN": "secret-token"})
        assert code == 0
        assert "name: gitea-axi-bridge" in out
        assert "gaxi get /repos/acme/widgets/issues state=open" in out
        assert "secret-token" not in out

    def test_version_reports_the_policy_bundle(self) -> None:
        code, out, _ = run_cli(["--version"])
        assert code == 0
        assert "  policy_bundle: " in out


def _quoted(line: str) -> str:
    return line.split(": ", 1)[1].strip('"')


if __name__ == "__main__":
    unittest.main()


class SetupAndRetryTest(unittest.TestCase):
    def test_setup_writes_the_skill_only_when_asked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "SKILL.md")
            code, out, _ = run_cli(["setup", "skill", "--path", path],
                                   repo=support.repository())
            assert code == 0
            assert "  outcome: written" in out
            assert "name: gitea-axi-bridge" in Path(path).read_text(encoding="utf-8")
            code, out, _ = run_cli(["setup", "skill", "--path", path])
            assert code == 1
            assert "already exists" in out

    def test_setup_installs_the_session_context_hook(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "settings.json")
            code, out, _ = run_cli(["setup", "hook", "--path", path])
            assert code == 0
            assert "  hook: SessionStart" in out
            settings = json.loads(Path(path).read_text(encoding="utf-8"))
            assert settings["hooks"]["SessionStart"][0]["hooks"][0]["command"] == "gaxi context"
            code, out, _ = run_cli(["setup", "hook", "--path", path])
            assert "  outcome: unchanged" in out

    def test_safe_requests_retry_once(self) -> None:
        code, _out, session = run_cli(
            ["get", "/repos/acme/widgets/pulls"],
            responses=[response(503, b"", media_type="text/plain"),
                       json_response(PULLS, headers={"X-Total-Count": "2"})])
        assert code == 0
        assert len(support.recorded(session)) == 2

    def test_unsafe_requests_are_attempted_once(self) -> None:
        code, _out, session = run_cli(
            ["post", "/repos/acme/widgets/issues", "title=x"],
            responses=[response(503, b"", media_type="text/plain")])
        assert code == 1
        assert len(support.recorded(session)) == 1


class OutsideRepositoryTest(unittest.TestCase):
    def test_home_substitutes_instance_state_and_setup_actions(self) -> None:
        code, out, _ = run_cli([], repo=RepositoryContext(),
                               env={"GITEA_SERVER": support.ORIGIN})
        assert code == 0
        assert "  server: https://gitea.example.com" in out
        assert "  identity: anonymous" in out
        assert "repository:" not in out
        assert "- gaxi auth add https://gitea.example.com" in out

    def test_context_names_the_absent_repository(self) -> None:
        code, out, _ = run_cli(["context"], repo=RepositoryContext())
        assert code == 0
        assert "  repository: none" in out
        assert "  branch: none" in out


class InputSourceTest(unittest.TestCase):
    def test_input_json_from_a_file(self) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
            handle.write('{"title": "From a file"}')
            path = handle.name
        try:
            code, _out, session = run_cli(
                ["post", "/repos/acme/widgets/issues", "--input-json", "@" + path],
                responses=[json_response({"number": 7, "title": "From a file",
                                          "state": "open", "updated_at": "t"}, status=201)])
        finally:
            Path(path).unlink()
        assert code == 0
        assert json.loads(support.recorded(session)[0]["body"]) == {"title": "From a file"}

    def test_put_verb_reaches_the_instance(self) -> None:
        document = {
            "swagger": "2.0", "basePath": "/api/v1",
            "paths": {"/user/starred/{owner}/{repo}": {"put": {
                "operationId": "userCurrentPutStar",
                "parameters": [
                    {"name": "owner", "in": "path", "type": "string", "required": True},
                    {"name": "repo", "in": "path", "type": "string", "required": True}],
                "responses": {"204": {"description": "APIEmpty"}}}}},
        }
        code, out, session = run_cli(["put", "/user/starred/acme/widgets"],
                                     document=document,
                                     responses=[response(204, b"", media_type="")])
        assert code == 0
        assert support.recorded(session)[0]["method"] == "PUT"
        assert "  status: 204" in out


ISSUE_MOVE = "post:/repos/{owner}/{repo}/projects/{id}/issues/{issue_id}/move"


class InputDescriptionTest(unittest.TestCase):
    def test_a_swagger_two_path_parameter_shows_its_description(self) -> None:
        code, out, _ = run_cli(["capability", "get:/repos/{owner}/{repo}/issues/{index}"])
        assert code == 0
        assert "inputs[3]{name,location,type,required,description}:" in out
        assert "  index,path,integer,true,Issue number within the repository." in out

    def test_an_openapi3_project_issue_shows_path_and_body_descriptions(self) -> None:
        code, out, _ = run_cli(["capability", ISSUE_MOVE], document=OPENAPI3_DOCUMENT)
        assert code == 0
        assert "  issue_id,path,integer,true,Internal id of the issue." in out
        assert "  column_id,body,integer,false,Column the issue moves to." in out

    def test_a_project_issue_route_advertises_the_reference_form_in_help(self) -> None:
        code, out, _ = run_cli(["capability", ISSUE_MOVE], document=OPENAPI3_DOCUMENT)
        assert code == 0
        assert (
            "  - gaxi post /repos/<owner>/<repo>/projects/<id>/issues/{issue_id}/move "
            'issue_id="<owner>/<repo>#<number>" --allow-unknown'
        ) in out.splitlines()

    def test_a_route_without_an_issue_id_advertises_no_reference_form(self) -> None:
        _, out, _ = run_cli(["capability", "get:/repos/{owner}/{repo}/issues/{index}"])
        assert "issue_id=" not in out

    def test_a_body_property_defined_only_by_a_ref_shows_the_referenced_schema(self) -> None:
        document = copy.deepcopy(DOCUMENT)
        definitions: Any = document["definitions"]
        definitions["CreateIssueOption"]["properties"]["closed"] = {"$ref": "#/definitions/Flag"}
        definitions["Flag"] = {"type": "boolean", "description": "Create the issue closed."}
        _, out, _ = run_cli(["capability", "post:/repos/{owner}/{repo}/issues"],
                            document=document)
        assert "  closed,body,boolean,false,Create the issue closed." in out

    def test_a_parameter_without_a_description_has_an_empty_cell(self) -> None:
        _, out, _ = run_cli(["capability", "get:/repos/{owner}/{repo}/issues/{index}"])
        assert "  owner,path,string,true," in out.splitlines()

    def test_a_body_property_description_is_shown_for_swagger_two(self) -> None:
        _, out, _ = run_cli(["capability", "post:/repos/{owner}/{repo}/issues"])
        assert "  closed,body,boolean,false,Create the issue already closed." in out

    def test_a_long_multiline_description_is_collapsed_and_clipped(self) -> None:
        text = "Line one.\n\n   Line two. " + "z" * 200
        document = copy.deepcopy(DOCUMENT)
        definitions: Any = document["definitions"]
        definitions["CreateIssueOption"]["properties"]["closed"]["description"] = text
        _, out, _ = run_cli(["capability", "post:/repos/{owner}/{repo}/issues"],
                            document=document)
        collapsed = " ".join(text.split())
        clipped = collapsed[:159] + "…"
        assert f"  closed,body,boolean,false,{clipped}" in out
        assert len(clipped) == 160

    def test_an_unresolvable_body_property_reference_keeps_the_detail_view(self) -> None:
        for ref in ("https://example.com/schemas.json#/Column", "#/components/schemas/Gone"):
            document = copy.deepcopy(OPENAPI3_DOCUMENT)
            components: Any = document["components"]
            schemas: Any = components["schemas"]
            schemas["MoveProjectIssueOption"]["properties"]["column_id"] = {"$ref": ref}
            code, out, _ = run_cli(["capability", ISSUE_MOVE], document=document)
            assert code == 0, out
            assert "  column_id,body,string,false," in out.splitlines(), ref
            assert "  issue_id,path,integer,true,Internal id of the issue." in out


class ListIdentityTest(unittest.TestCase):
    def test_the_internal_id_is_projected_and_not_reported_as_omitted(self) -> None:
        issue = {"id": 1091, "number": 250, "title": "Ship", "state": "open",
                 "updated_at": "t", "body": "b"}
        code, out, _ = run_cli(["get", "/repos/acme/widgets/issues"],
                               responses=[json_response([issue])])
        assert code == 0
        assert "issues[1]{id,number,title,state}:" in out
        assert "  1091,250,Ship,open" in out
        assert "omitted[2]: updated_at, body" in out
