"""Project issue references: `owner/repo#N` becomes the internal id before the mutation.

The scripted transport stands in for the instance, so the issue lookup is answered
by the test rather than the network.
"""

import shlex
import unittest
from typing import cast, override

from gaxi.catalog import Catalog
from gaxi.issue_ref import is_project_issue_route, reference_hint
from gaxi.options import RequestOptions
from tests.gaxi import support
from tests.gaxi.openapi3_fixtures import OPENAPI3_DOCUMENT
from tests.gaxi.support import json_response, response, run_cli

MOVE = "/repos/acme/widgets/projects/3/issues/{}/move"
MOVE_PLACEHOLDER = "/repos/acme/widgets/projects/3/issues/{issue_id}/move"
ADD_PLACEHOLDER = "/repos/acme/widgets/projects/3/columns/4/issues/{issue_id}"
ADD_REFERENCE = "/repos/acme/widgets/projects/3/columns/4/issues/acme/widgets#250"
REMOVE = "/repos/acme/widgets/projects/3/columns/4/issues/{}"
LOOKUP_PATH = "/repos/{owner}/{repo}/issues/{index}"
ENCODED_REF = "acme%2Fwidgets%23250"
REFERENCE = "issue_id=acme/widgets#250"
ISSUE_250 = {"id": 1091, "number": 250, "title": "Ship"}
ALLOW_UNKNOWN = "--allow-unknown"


def without_lookup() -> dict[str, object]:
    paths = dict(cast("dict[str, object]", OPENAPI3_DOCUMENT["paths"]))
    del paths[LOOKUP_PATH]
    return {**OPENAPI3_DOCUMENT, "paths": paths}


def hint_argv(out: str) -> list[str]:
    """The argv of the one `gaxi post` hint in an output, without the executable name."""
    [line] = [
        line.strip()[len("- "):]
        for line in out.splitlines()
        if line.strip().startswith("- gaxi post ")
    ]
    return shlex.split(line)[1:]


class ProjectIssueReferenceTest(unittest.TestCase):
    def test_an_encoded_reference_in_the_path_is_resolved_before_the_move(self) -> None:
        code, _, session = run_cli(
            ["post", MOVE.format(ENCODED_REF), "column_id=7", ALLOW_UNKNOWN],
            responses=[json_response(ISSUE_250), response(204, b"")],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 0
        lookup, move = support.recorded(session)
        assert lookup["method"] == "GET"
        assert str(lookup["url"]).endswith("/repos/acme/widgets/issues/250")
        assert move["method"] == "POST"
        assert str(move["url"]).endswith("/repos/acme/widgets/projects/3/issues/1091/move")
        assert move["body"] == b'{"column_id": 7}'

    def test_an_issue_id_assignment_is_resolved_on_the_move_route(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE_PLACEHOLDER, REFERENCE, "column_id=7", ALLOW_UNKNOWN],
            responses=[json_response(ISSUE_250), response(204, b"")],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 0, out
        lookup, move = support.recorded(session)
        assert str(lookup["url"]).endswith("/repos/acme/widgets/issues/250")
        assert str(move["url"]).endswith("/repos/acme/widgets/projects/3/issues/1091/move")
        assert move["body"] == b'{"column_id": 7}'

    def test_an_issue_id_assignment_is_resolved_on_the_add_to_column_route(self) -> None:
        code, _, session = run_cli(
            ["post", ADD_PLACEHOLDER, REFERENCE, ALLOW_UNKNOWN],
            responses=[json_response(ISSUE_250), response(204, b"")],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 0
        _, add = support.recorded(session)
        assert str(add["url"]).endswith("/projects/3/columns/4/issues/1091")

    def test_an_issue_id_assignment_that_is_a_bare_integer_needs_no_lookup(self) -> None:
        code, _, session = run_cli(
            ["post", MOVE_PLACEHOLDER, "issue_id=1091", "column_id=7", ALLOW_UNKNOWN],
            responses=[response(204, b"")],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 0
        [move] = support.recorded(session)
        assert str(move["url"]).endswith("/projects/3/issues/1091/move")

    def test_a_bare_integer_in_the_path_is_the_internal_id_and_needs_no_lookup(self) -> None:
        code, _, session = run_cli(
            ["post", MOVE.format("1091"), "column_id=7", ALLOW_UNKNOWN],
            responses=[response(204, b"")],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 0
        [move] = support.recorded(session)
        assert str(move["url"]).endswith("/projects/3/issues/1091/move")

    def test_the_lookup_carries_the_bound_credential(self) -> None:
        _, _, session = run_cli(
            ["post", MOVE.format(ENCODED_REF), "column_id=7", ALLOW_UNKNOWN],
            responses=[json_response(ISSUE_250), response(204, b"")],
            document=OPENAPI3_DOCUMENT,
            env={"GITEA_SERVER": support.ORIGIN, "GITEA_TOKEN": "secret-token"},
        )
        lookup = support.recorded(session)[0]
        assert "secret-token" in str(lookup["headers"])

    def test_a_missing_issue_is_a_structured_failure_and_nothing_is_posted(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE.format(ENCODED_REF), "column_id=7", ALLOW_UNKNOWN],
            responses=[json_response({"message": "not found"}, status=404)],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert "cannot resolve issue acme/widgets#250" in out
        assert "status: 404" in out
        assert len(support.recorded(session)) == 1

    def test_a_lookup_without_an_integer_id_is_a_structured_failure(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE.format(ENCODED_REF), "column_id=7", ALLOW_UNKNOWN],
            responses=[json_response({"id": "1091"})],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert "the issue response has no integer id" in out
        assert len(support.recorded(session)) == 1

    def test_a_lookup_that_is_not_json_is_a_structured_failure(self) -> None:
        code, out, _ = run_cli(
            ["post", MOVE.format(ENCODED_REF), "column_id=7", ALLOW_UNKNOWN],
            responses=[response(200, b"<html>")],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert "the issue response has no integer id" in out

    def test_an_instance_without_the_issue_lookup_refuses_the_reference(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE.format(ENCODED_REF), "column_id=7", ALLOW_UNKNOWN],
            document=without_lookup(),
        )
        assert code == 1
        assert "get:/repos/{owner}/{repo}/issues/{index} is not advertised" in out
        assert support.recorded(session) == []


class PolicyOrderingTest(unittest.TestCase):
    def test_a_refused_mutation_sends_no_request_not_even_the_lookup(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE.format(ENCODED_REF), "column_id=7"],
            responses=[json_response(ISSUE_250)],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert "requires --allow-unknown" in out
        assert support.recorded(session) == []

    def test_a_refused_assignment_form_sends_no_request_not_even_the_lookup(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE_PLACEHOLDER, REFERENCE, "column_id=7"],
            responses=[json_response(ISSUE_250)],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert "requires --allow-unknown" in out
        assert support.recorded(session) == []

    def test_a_policy_refusal_is_not_hidden_by_a_failing_lookup(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE.format(ENCODED_REF), "column_id=7"],
            responses=[json_response({"message": "not found"}, status=404)],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert "requires --allow-unknown" in out
        assert "cannot resolve" not in out
        assert support.recorded(session) == []

    def test_a_refused_dry_run_does_no_lookup_either(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE.format(ENCODED_REF), "column_id=7", "--dry-run"],
            responses=[json_response(ISSUE_250)],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert "requires --allow-unknown" in out
        assert support.recorded(session) == []


class DryRunTest(unittest.TestCase):
    def test_a_dry_run_looks_the_reference_up_and_shows_the_resolution(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE.format(ENCODED_REF), "column_id=7", ALLOW_UNKNOWN, "--dry-run"],
            responses=[json_response(ISSUE_250)],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 0
        [lookup] = support.recorded(session)
        assert lookup["method"] == "GET"
        assert "  issue_ref: acme/widgets#250 -> 1091" in out
        assert "  request: POST /repos/acme/widgets/projects/3/issues/1091/move" in out
        assert "  sent: false" in out

    def test_a_dry_run_with_a_bare_integer_shows_no_resolution(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE.format("1091"), "column_id=7", ALLOW_UNKNOWN, "--dry-run"],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 0
        assert support.recorded(session) == []
        assert "issue_ref" not in out


class UnencodedReferenceHintTest(unittest.TestCase):
    def test_an_unencoded_reference_in_the_path_is_answered_with_the_assignment_form(
        self,
    ) -> None:
        code, out, session = run_cli(
            ["post", "/repos/acme/widgets/projects/3/issues/acme/widgets#250/move",
             "column_id=7", ALLOW_UNKNOWN],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert "no advertised capability for POST" in out
        assert (
            "  - gaxi post /repos/acme/widgets/projects/3/issues/{issue_id}/move "
            "issue_id=acme/widgets#250 column_id=7 --allow-unknown"
        ) in out.splitlines()
        assert support.recorded(session) == []

    def test_an_add_route_reference_in_the_path_is_answered_with_the_assignment_form(
        self,
    ) -> None:
        code, out, _ = run_cli(
            ["post", "/repos/acme/widgets/projects/3/columns/4/issues/acme/widgets#250",
             ALLOW_UNKNOWN, "--dry-run"],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert (
            "  - gaxi post /repos/acme/widgets/projects/3/columns/4/issues/{issue_id} "
            "issue_id=acme/widgets#250 --dry-run --allow-unknown"
        ) in out.splitlines()

    def test_a_reference_hint_keeps_the_callers_dry_run(self) -> None:
        code, out, session = run_cli(
            ["post", "/repos/acme/widgets/projects/3/issues/acme/widgets#250/move",
             "column_id=7", "--dry-run"],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert support.recorded(session) == []
        assert "--dry-run" in hint_argv(out)

    def test_a_reference_hint_names_no_route_outside_the_post_issue_routes(self) -> None:
        for method, path in (
            ("delete", "/repos/acme/widgets/projects/3/columns/4/issues/acme/widgets#250"),
            ("delete", "/repos/acme/widgets/projects/3/issues/acme/widgets#250/move"),
            ("post", "/repos/acme/widgets/projects/3/issues/acme/widgets#250/archive"),
            ("post", "/repos/acme/widgets/issues/acme/widgets#250/move"),
        ):
            assert reference_hint(method, path, []) is None, path

    def test_a_reference_hint_covers_the_org_and_user_scopes(self) -> None:
        for scope in ("/orgs/acme", "/users/acme"):
            hint = reference_hint("post", f"{scope}/projects/3/issues/acme/widgets#250/move", [])
            assert hint is not None
            assert hint.startswith("gaxi post " + scope + "/projects/3/issues/{issue_id}/move ")

    def test_a_reference_outside_a_project_route_gets_no_assignment_hint(self) -> None:
        code, out, _ = run_cli(
            ["get", "/repos/acme/widgets/issues/acme/widgets#250"],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert "issue_id=" not in out

    def test_a_project_path_without_a_reference_gets_no_assignment_hint(self) -> None:
        code, out, _ = run_cli(
            ["post", "/repos/acme/widgets/projects/3/archive"],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert "issue_id=" not in out


class IssueAssignmentErrorTest(unittest.TestCase):
    def test_a_placeholder_without_a_value_is_a_usage_error(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE_PLACEHOLDER, "column_id=7", ALLOW_UNKNOWN],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 2
        assert "needs issue_id as issue_id=<id>" in out
        assert support.recorded(session) == []

    def test_an_assignment_on_a_path_that_already_names_the_issue_is_refused(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE.format("1091"), "issue_id=1091", "column_id=7", ALLOW_UNKNOWN],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 2
        assert "issue_id is already in the path" in out
        assert support.recorded(session) == []

    def test_a_repeated_issue_id_assignment_is_refused(self) -> None:
        code, out, session = run_cli(
            ["post", MOVE_PLACEHOLDER, "issue_id=1091", "issue_id=1092", "column_id=7",
             ALLOW_UNKNOWN],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 2
        assert "issue_id was supplied more than once" in out
        assert support.recorded(session) == []

    def test_an_issue_id_assignment_on_a_route_without_one_is_an_unknown_input(self) -> None:
        code, out, session = run_cli(
            ["get", "/repos/acme/widgets/issues/250", "issue_id=1091"],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 2
        assert "declares no input named issue_id" in out
        assert support.recorded(session) == []


class ReferenceScopeTest(unittest.TestCase):
    @override
    def setUp(self) -> None:
        self.document = OPENAPI3_DOCUMENT

    def test_a_reference_on_an_ordinary_issue_route_is_left_alone(self) -> None:
        code, _, session = run_cli(
            ["get", "/repos/acme/widgets/issues/" + ENCODED_REF],
            responses=[json_response(ISSUE_250)],
            document=self.document,
        )
        assert code == 0
        [request] = support.recorded(session)
        assert str(request["url"]).endswith("/repos/acme/widgets/issues/" + ENCODED_REF)

    def test_a_value_that_is_not_a_reference_is_sent_as_given(self) -> None:
        for value in ("widgets", "acme%2Fwidgets", "acme%2Fwidgets%23"):
            code, _, session = run_cli(
                ["post", MOVE.format(value), "column_id=7", ALLOW_UNKNOWN],
                responses=[response(204, b"")],
                document=self.document,
            )
            assert code == 0
            [move] = support.recorded(session)
            assert str(move["url"]).endswith("/projects/3/issues/" + value + "/move")


class ReplayedHintTest(unittest.TestCase):
    def test_the_policy_refusal_hint_replays_as_a_dry_run_that_sends_no_mutation(self) -> None:
        code, out, _ = run_cli(
            ["post", MOVE.format(ENCODED_REF), "column_id=7", "--dry-run"],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        argv = hint_argv(out)
        assert argv[0] == "post"
        assert "--dry-run" in argv
        assert ALLOW_UNKNOWN in argv
        code, out, session = run_cli(
            argv,
            responses=[json_response(ISSUE_250)],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 0
        assert [request["method"] for request in support.recorded(session)] == ["GET"]
        assert "  sent: false" in out

    def test_the_unencoded_hint_replays_as_a_dry_run_that_sends_no_mutation(self) -> None:
        code, out, _ = run_cli(
            ["post", "/repos/acme/widgets/projects/3/issues/acme/widgets#250/move",
             "column_id=7", "--dry-run", ALLOW_UNKNOWN],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        argv = hint_argv(out)
        assert "--dry-run" in argv
        assert ALLOW_UNKNOWN in argv
        code, out, session = run_cli(
            argv,
            responses=[json_response(ISSUE_250)],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 0
        assert [request["method"] for request in support.recorded(session)] == ["GET"]
        assert "  sent: false" in out

    def test_a_replay_of_a_real_mutation_keeps_it_a_mutation(self) -> None:
        code, out, _ = run_cli(
            ["post", MOVE.format(ENCODED_REF), "column_id=7"],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        argv = hint_argv(out)
        assert "--dry-run" not in argv
        assert ALLOW_UNKNOWN in argv


class ReplayFlagsTest(unittest.TestCase):
    def test_the_callers_fixed_flags_carry_into_a_replay_without_repeats(self) -> None:
        options = RequestOptions(dry_run=True, allow_unknown=True)
        assert options.replay_flags(["--allow-unknown"]) == ["--dry-run", "--allow-unknown"]
        assert options.replay_flags(["--yes"]) == ["--dry-run", "--allow-unknown", "--yes"]
        assert RequestOptions(yes=True).replay_flags(["--yes"]) == ["--yes"]
        assert RequestOptions().replay_flags(["--yes"]) == ["--yes"]


class RemovalRouteTest(unittest.TestCase):
    def test_only_the_post_add_and_move_routes_take_an_issue_reference(self) -> None:
        catalog = Catalog.from_document(OPENAPI3_DOCUMENT, origin=support.ORIGIN)
        by_key = catalog.by_key
        assert is_project_issue_route(
            by_key["post:/repos/{owner}/{repo}/projects/{id}/columns/{column_id}/issues/{issue_id}"],
        )
        assert is_project_issue_route(
            by_key["post:/repos/{owner}/{repo}/projects/{id}/issues/{issue_id}/move"],
        )
        assert not is_project_issue_route(
            by_key["delete:/repos/{owner}/{repo}/projects/{id}/columns/{column_id}/issues/{issue_id}"],
        )
        assert not is_project_issue_route(by_key["get:/repos/{owner}/{repo}/issues/{index}"])

    def test_a_removal_with_an_encoded_reference_is_sent_as_given_and_never_looked_up(
        self,
    ) -> None:
        code, _, session = run_cli(
            ["delete", REMOVE.format(ENCODED_REF), "--yes"],
            responses=[response(204, b"")],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 0
        [removal] = support.recorded(session)
        assert removal["method"] == "DELETE"
        assert str(removal["url"]).endswith("/projects/3/columns/4/issues/" + ENCODED_REF)

    def test_a_removal_with_an_issue_id_assignment_is_refused_before_any_request(self) -> None:
        code, out, session = run_cli(
            ["delete", REMOVE.format("1091"), REFERENCE, "--yes"],
            responses=[json_response(ISSUE_250)],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 2
        assert "declares no input named issue_id" in out
        assert support.recorded(session) == []

    def test_a_removal_with_an_unencoded_reference_gets_no_hint_and_no_lookup(self) -> None:
        code, out, session = run_cli(
            ["delete", REMOVE.format("acme/widgets#250"), "--yes"],
            responses=[json_response(ISSUE_250)],
            document=OPENAPI3_DOCUMENT,
        )
        assert code == 1
        assert "issue_id=" not in out
        assert support.recorded(session) == []

    def test_a_removal_hint_names_no_route_for_a_reference(self) -> None:
        assert reference_hint("delete", ADD_REFERENCE, []) is None


class EmptyIssueAssignmentTest(unittest.TestCase):
    def test_an_empty_issue_id_is_a_usage_error_and_nothing_is_sent(self) -> None:
        cases: tuple[tuple[str, list[str]], ...] = (
            (MOVE_PLACEHOLDER, ["column_id=7"]),
            (ADD_PLACEHOLDER, []),
        )
        for path, options in cases:
            for value in ("", "   "):
                code, out, session = run_cli(
                    ["post", path, f"issue_id={value}", *options, ALLOW_UNKNOWN],
                    document=OPENAPI3_DOCUMENT,
                )
                assert code == 2, path
                assert "needs issue_id as issue_id=<id>" in out
                assert support.recorded(session) == [], path


class DryRunHelpTest(unittest.TestCase):
    def test_help_says_a_dry_run_still_looks_an_issue_reference_up(self) -> None:
        code, out, _ = run_cli(["post", "--help"])
        assert code == 0
        assert "without sending the mutation" in out
        assert "still makes a GET lookup first" in out
