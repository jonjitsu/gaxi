"""One resolved request, and what running it produced.

Both the invoker and the result shaper need these two values, so they live
apart from either.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gaxi.binding import Binding
    from gaxi.capability import Capability
    from gaxi.classify import Classification
    from gaxi.document import Document
    from gaxi.issue_ref import IssueRef
    from gaxi.jsonshape import JsonValue
    from gaxi.options import RequestOptions
    from gaxi.planner import Planner
    from gaxi.policy import Properties
    from gaxi.session import Session
    from gaxi.transport import Response


@dataclass(frozen=True)
class JqRender:
    """A jq-transformed JSON value waiting for format-specific encoding."""

    value: JsonValue


class Outcome:
    """What a command produced: a document, a JSON body, or exact bytes for `--raw`."""

    def __init__(
        self,
        document: Document | None = None,
        raw: bytes | None = None,
        exit_code: int = 0,
        *,
        json_body: JsonValue = None,
        emit_json_body: bool = False,
        jq_render: JqRender | None = None,
    ) -> None:
        self.document = document
        self.raw = raw
        self.exit_code = exit_code
        self.json_body = json_body
        self.emit_json_body = emit_json_body
        self.jq_render = jq_render


@dataclass(frozen=True)
class Invocation:
    """One resolved request: what it addresses and what policy says about it."""

    session: Session
    cap: Capability
    props: Properties
    binding: Binding
    planner: Planner
    method: str
    path: str
    issue_ref: IssueRef | None = None

    @property
    def request(self) -> RequestOptions:
        """The request options this invocation was given."""
        return self.session.options.request

    @property
    def request_line(self) -> str:
        """The request as it is reported in results and failures."""
        return f"{self.method.upper()} {self.path}"


@dataclass(frozen=True)
class Fetched:
    """One resolved request, its final response, and how that response was classified."""

    invocation: Invocation
    classification: Classification
    response: Response
