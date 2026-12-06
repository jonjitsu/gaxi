"""Project issue references: `owner/repo#N` for a project route's `issue_id`.

Project routes take an issue's internal id, which the web UI never shows; the
issue's number is what a person knows. A caller names the issue as
`issue_id=owner/repo#N` on a placeholder path, or puts the percent-encoded
reference in the path itself. The bridge resolves it through the advertised
issue lookup after local refusals and before the request is sent. A bare value
passes through unchanged, as the internal id it already is.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
from urllib.parse import quote, unquote

from gaxi.binding import split_assignment
from gaxi.errors import GaxiError, UsageError
from gaxi.http import FIRST_FAILURE, FIRST_SUCCESS, request_headers
from gaxi.naming import command, shell_quote
from gaxi.suggestions import build, capabilities, capability

if TYPE_CHECKING:
    from collections.abc import Sequence

    from gaxi.capability import Capability
    from gaxi.invocation import Invocation
    from gaxi.session import Session
    from gaxi.transport import Response

ISSUE_PARAM = "issue_id"
ISSUE_SEGMENT = "{issue_id}"
ISSUE_LOOKUP = "get:/repos/{owner}/{repo}/issues/{index}"
REFERENCE = re.compile(r"^(?P<owner>[^/#\s]+)/(?P<repo>[^/#\s]+)#(?P<index>[0-9]+)$")
UNENCODED = re.compile(r"/issues/(?P<owner>[^/#\s]+)/(?P<repo>[^/#\s]+)#(?P<index>[0-9]+)(?=/|$)")
TEMPLATE_FIELD = re.compile(r"\{([^{}]+)\}")
REFERENCE_FORM = "<owner>/<repo>#<number>"
# Only the advertised POST add and move routes take a reference. The same
# templates also advertise DELETE, which must never look an issue up. The scope
# and project segments match a template's braces or a concrete value, because a
# hint is checked after its owner, repo, and project have been filled in.
ROUTE_SCOPE = r"/(?:repos/[^/]+/[^/]+|orgs/[^/]+|users/[^/]+)"
ISSUE_ROUTES = (
    re.compile(ROUTE_SCOPE + r"/projects/[^/]+/columns/[^/]+/issues/\{issue_id\}"),
    re.compile(ROUTE_SCOPE + r"/projects/[^/]+/issues/\{issue_id\}/move"),
)


@dataclass(frozen=True)
class IssueRef:
    """The `owner/repo#N` a caller named, and the internal id it resolved to."""

    reference: str
    internal: str

    def describe(self) -> str:
        """The resolution as one line, for dry-run output."""
        return f"{self.reference} -> {self.internal}"


def is_project_issue_route(cap: Capability) -> bool:
    """Whether a route takes the issue reference: an advertised POST add or move route."""
    return _is_issue_route(cap.method, cap.path)


def _is_issue_route(method: str, template: str) -> bool:
    return method == "post" and any(route.fullmatch(template) for route in ISSUE_ROUTES)


def take_assignment(
    cap: Capability,
    path: str,
    path_values: dict[str, str],
    assignments: Sequence[str],
) -> tuple[str, dict[str, str], list[str]]:
    """Fill a project route's issue placeholder from its `issue_id=` assignment.

    The value is percent-encoded into the placeholder segment, so it takes the same
    path as a reference typed into the path. Nothing is looked up here.
    Returns the path, its values, and the assignments left for binding.
    """
    segment = _issue_segment(cap, path)
    if segment is None:
        return path, path_values, list(assignments)
    text, start, end = segment
    named, rest = _partition(assignments)
    if text != ISSUE_SEGMENT:
        _reject_issue_in_path(cap, named)
        return path, path_values, rest
    encoded = _encoded_issue(cap, named)
    return (
        path[:start] + encoded + path[end:],
        {**path_values, ISSUE_PARAM: encoded},
        rest,
    )


def _partition(assignments: Sequence[str]) -> tuple[list[str], list[str]]:
    """The `issue_id=` assignments, and every other assignment."""
    named = [item for item in assignments if _names_issue(item)]
    return named, [item for item in assignments if not _names_issue(item)]


def _reject_issue_in_path(cap: Capability, named: Sequence[str]) -> None:
    if named:
        msg = f"issue_id is already in the path of {cap.key}; drop the issue_id assignment"
        raise UsageError(msg, details=[("capability", cap.key)])


def _encoded_issue(cap: Capability, named: Sequence[str]) -> str:
    """The single `issue_id=` value, percent-encoded to fill the placeholder segment."""
    if len(named) > 1:
        msg = "issue_id was supplied more than once"
        raise UsageError(msg, details=[("input", ISSUE_PARAM)])
    value = split_assignment(named[0])[1] if named else ""
    if not value.strip():
        msg = f"{cap.key} needs issue_id as issue_id=<id> or issue_id={REFERENCE_FORM}"
        raise UsageError(
            msg, details=[("capability", cap.key)], help_commands=build(capability(cap.key))
        )
    return quote(value, safe="")


def resolve_issue_ref(inv: Invocation) -> Invocation:
    """The invocation with an `owner/repo#N` issue segment replaced by its internal id.

    A bare value, or anything that is not a reference, is left as it is. Call this
    only after local refusals, so a request the policy stops never reaches the lookup.
    """
    segment = _issue_segment(inv.cap, inv.path)
    if segment is None:
        return inv
    text, start, end = segment
    reference = REFERENCE.match(unquote(text))
    if reference is None:
        return inv
    owner, repo, index = reference.group("owner", "repo", "index")
    internal = _internal_id(inv.session, owner, repo, index)
    return replace(
        inv,
        path=inv.path[:start] + internal + inv.path[end:],
        issue_ref=IssueRef(f"{owner}/{repo}#{index}", internal),
    )


def reference_hint(
    method: str,
    path: str,
    assignments: Sequence[str],
    options: Sequence[str] = (),
) -> str | None:
    """The assignment form of an add or move path that spelled `owner/repo#N` in a segment.

    Returns None unless the path, with the reference made into the placeholder, is an
    advertised POST issue route. The caller's `options` carry forward, so a replayed
    hint keeps `--dry-run` and the acknowledgements the caller gave.
    """
    found = UNENCODED.search(path)
    if found is None:
        return None
    templated = path[: found.start()] + "/issues/" + ISSUE_SEGMENT + path[found.end() :]
    if not _is_issue_route(method, templated):
        return None
    reference = f"{found.group('owner')}/{found.group('repo')}#{found.group('index')}"
    head = command(method, templated, [(ISSUE_PARAM, reference)])
    return " ".join([head, *(shell_quote(item) for item in [*assignments, *options])])


def reference_command(method: str, example: str, options: Sequence[str] = ()) -> str:
    """A command template that names the issue by `owner/repo#N` rather than its id."""
    templated = example.replace(f"<{ISSUE_PARAM}>", ISSUE_SEGMENT)
    return command(method, templated, [(ISSUE_PARAM, REFERENCE_FORM)], options)


def _names_issue(assignment: str) -> bool:
    return split_assignment(assignment)[0] == ISSUE_PARAM


def _issue_segment(cap: Capability, path: str) -> tuple[str, int, int] | None:
    """The text and span of a project route's issue segment in a concrete path."""
    if not is_project_issue_route(cap):
        return None
    found = cap.matcher.match(path)
    if found is None:  # pragma: no cover - the catalog matched this path already
        return None
    start, end = found.span(ISSUE_PARAM)
    return found[ISSUE_PARAM], start, end


def _internal_id(session: Session, owner: str, repo: str, index: str) -> str:
    """Look the issue up by number through the advertised lookup; return its internal id."""
    ref = f"{owner}/{repo}#{index}"
    lookup = session.catalog.by_key.get(ISSUE_LOOKUP)
    if lookup is None or not lookup.available:
        msg = f"cannot resolve issue {ref}: {ISSUE_LOOKUP} is not advertised"
        raise GaxiError(
            msg,
            details=[("issue", ref), ("capability", ISSUE_LOOKUP)],
            help_commands=build(capabilities("issue")),
        )
    values = {
        "owner": quote(owner, safe=""),
        "repo": quote(repo, safe=""),
        "index": index,
    }
    request_path = TEMPLATE_FIELD.sub(lambda found: values[found.group(1)], lookup.path)
    url = session.instance.url(request_path)
    response = session.send("GET", url, headers=request_headers(lookup, session.credential))
    if not FIRST_SUCCESS <= response.status < FIRST_FAILURE:
        msg = f"cannot resolve issue {ref}: the instance answered {response.status}"
        raise GaxiError(
            msg,
            status=response.status,
            request=f"GET {request_path}",
            details=[("issue", ref)],
            help_commands=build(capability(ISSUE_LOOKUP)),
        )
    return _identifier(response, ref)


def _identifier(response: Response, ref: str) -> str:
    try:
        payload = json.loads(response.read_all())
    except ValueError:
        payload = None
    identifier = payload.get("id") if isinstance(payload, dict) else None
    if not isinstance(identifier, int) or isinstance(identifier, bool):
        msg = f"cannot resolve issue {ref}: the issue response has no integer id"
        raise GaxiError(msg, details=[("issue", ref)])
    return str(identifier)
