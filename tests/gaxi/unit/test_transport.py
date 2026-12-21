"""The HTTP exchange: header handling, scheme policy, and failure mapping."""

import http.client
import io
import unittest
import unittest.mock
import urllib.error
from email.message import Message
from typing import Any, cast

import pytest

from gaxi.errors import GaxiError
from gaxi.transport import (
    USER_AGENT,
    Headers,
    RecordingTransport,
    Response,
    Transport,
    _NoRedirect,
)


def raw_response(status: int, pairs: list[tuple[str, str]], body: bytes) -> Any:
    message = Message()
    for name, value in pairs:
        message[name] = value

    class Raw:
        headers = message

        def __init__(self) -> None:
            self.status = status
            self._body = io.BytesIO(body)

        def read(self, amt: int = -1) -> bytes:
            return self._body.read(amt)

    return Raw()


def http_error(
    *,
    body: bytes = b"nope",
    read_error: BaseException | None = None,
    close_error: BaseException | None = None,
) -> tuple[urllib.error.HTTPError, unittest.mock.Mock]:
    """Build an ``HTTPError`` whose body read or ``close`` can fail after acceptance."""

    class Body:
        def read(self, _amt: int = -1) -> bytes:
            if read_error is not None:
                raise read_error
            return body

        def close(self) -> None:
            if close_error is not None:
                raise close_error

    error = urllib.error.HTTPError(
        "https://gitea.example.com/x",
        404,
        "Not Found",
        Message(),
        Body(),  # type: ignore[arg-type]
    )
    closer = unittest.mock.Mock(wraps=error.close)
    cast("Any", error).close = closer
    return error, closer


class HeadersTest(unittest.TestCase):
    def test_lookup_ignores_case_but_keeps_the_original_name(self) -> None:
        headers = Headers([("Content-Type", "application/json")])
        assert headers.get("content-TYPE") == "application/json"
        assert "CONTENT-TYPE" in headers
        assert headers.items() == [("Content-Type", "application/json")]

    def test_absent_header_returns_the_default(self) -> None:
        headers = Headers()
        assert headers.get("ETag") is None
        assert headers.get("ETag", "none") == "none"
        assert "ETag" not in headers


class ResponseTest(unittest.TestCase):
    def test_media_type_drops_parameters(self) -> None:
        response = Response(200, [("Content-Type", "TEXT/Plain; charset=UTF-8")])
        assert response.media_type == "text/plain"

    def test_charset_is_read_from_the_content_type(self) -> None:
        assert Response(200, [("Content-Type", "text/plain; charset=latin-1")]).charset == "latin-1"
        assert Response(200, [("Content-Type", 'text/plain; charset="utf-16"')]).charset == "utf-16"
        assert Response(200, [("Content-Type", "text/plain; boundary=x")]).charset == "utf-8"
        assert Response(200, []).charset == "utf-8"

    def test_reading_drains_the_stream_once(self) -> None:
        stream = io.BytesIO(b"payload")
        response = Response(200, [], stream=stream)
        assert response.read_all() == b"payload"
        assert response.stream is None
        assert not stream.closed
        assert response.read_all() == b"payload"

    def test_a_failed_unrelated_stream_read_keeps_the_stream_reference(self) -> None:
        class FailingBody:
            closed = False

            def read(self, _amt: int = -1) -> bytes:
                raise OSError("read failed")

            def close(self) -> None:
                self.closed = True

        stream = FailingBody()
        response = Response(200, [], stream=stream)
        with pytest.raises(OSError, match="read failed"):
            response.read_all()
        assert response.stream is stream
        assert not stream.closed

    def test_a_stream_body_read_failure_still_closes_an_http_error_wrapper(self) -> None:
        error, closer = http_error(read_error=OSError("read failed"))
        response = Response(404, [], stream=error)
        with pytest.raises(OSError, match="read failed"):
            response.read_all()
        closer.assert_called_once()
        assert response.stream is None

    def test_streamed_http_error_cleanup_propagates_base_exception_and_clears_stream(
        self,
    ) -> None:
        error, _closer = http_error(close_error=GeneratorExit())
        response = Response(404, [], stream=error)
        with pytest.raises(GeneratorExit):
            response.read_all()
        assert response.stream is None


class TransportTest(unittest.TestCase):
    def test_only_http_and_https_are_requested(self) -> None:
        with pytest.raises(GaxiError) as caught:
            Transport().send("GET", "file:///etc/passwd")
        assert "only http and https" in caught.value.message
        with pytest.raises(GaxiError) as caught:
            Transport().send("GET", "gitea.example.com/api")
        assert "a scheme-less URL" in caught.value.message

    def test_a_successful_response_carries_headers_and_body(self) -> None:
        transport = Transport()
        sent: dict[str, Any] = {}

        def opener(request: Any, timeout: int) -> Any:
            sent["request"] = request
            sent["timeout"] = timeout
            return raw_response(200, [("Content-Type", "application/json")], b"{}")

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        response = transport.send("get", "https://gitea.example.com/x", {"X-Extra": "1"})
        assert response.status == 200
        assert response.body == b"{}"
        assert sent["request"].get_header("User-agent") == USER_AGENT
        assert sent["request"].get_header("X-extra") == "1"
        assert sent["request"].get_method() == "GET"

    def test_a_streamed_response_keeps_the_handle_open(self) -> None:
        transport = Transport()
        def opener(request: Any, timeout: int) -> Any:
            return raw_response(200, [], b"chunk")

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        response = transport.send("GET", "https://gitea.example.com/x", stream=True)
        assert response.body == b""
        assert response.read_all() == b"chunk"

    def test_an_http_error_is_a_response_not_a_failure(self) -> None:
        transport = Transport()
        holders: list[tuple[urllib.error.HTTPError, unittest.mock.Mock]] = []

        def opener(request: Any, timeout: int) -> Any:
            error, closer = http_error()
            holders.append((error, closer))
            raise error

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        response = transport.send("GET", "https://gitea.example.com/x")
        assert response.status == 404
        assert response.body == b"nope"
        assert len(holders) == 1
        holders[0][1].assert_called_once()

    def test_a_buffered_http_error_body_read_failure_still_closes_the_wrapper(self) -> None:
        transport = Transport()
        holders: list[tuple[urllib.error.HTTPError, unittest.mock.Mock]] = []

        def opener(request: Any, timeout: int) -> Any:
            error, closer = http_error(read_error=TimeoutError("read timed out"))
            holders.append((error, closer))
            raise error

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        with pytest.raises(TimeoutError, match="read timed out"):
            transport.send("GET", "https://gitea.example.com/x")
        assert len(holders) == 1
        holders[0][1].assert_called_once()

    def test_buffered_http_error_cleanup_failure_does_not_mask_a_successful_read(self) -> None:
        transport = Transport()
        holders: list[tuple[urllib.error.HTTPError, unittest.mock.Mock]] = []

        def opener(request: Any, timeout: int) -> Any:
            error, closer = http_error(close_error=OSError("close failed"))
            holders.append((error, closer))
            raise error

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        response = transport.send("GET", "https://gitea.example.com/x")
        assert response.status == 404
        assert response.body == b"nope"
        holders[0][1].assert_called_once()

    def test_buffered_http_error_cleanup_propagates_keyboard_interrupt(self) -> None:
        transport = Transport()

        def opener(request: Any, timeout: int) -> Any:
            error, _closer = http_error(close_error=KeyboardInterrupt())
            raise error

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        with pytest.raises(KeyboardInterrupt):
            transport.send("GET", "https://gitea.example.com/x")

    def test_buffered_http_error_cleanup_propagates_generator_exit(self) -> None:
        transport = Transport()

        def opener(request: Any, timeout: int) -> Any:
            error, _closer = http_error(close_error=GeneratorExit())
            raise error

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        with pytest.raises(GeneratorExit):
            transport.send("GET", "https://gitea.example.com/x")

    def test_buffered_http_error_cleanup_failure_does_not_mask_a_read_error(self) -> None:
        transport = Transport()
        holders: list[tuple[urllib.error.HTTPError, unittest.mock.Mock]] = []

        def opener(request: Any, timeout: int) -> Any:
            error, closer = http_error(
                read_error=TimeoutError("read timed out"),
                close_error=OSError("close failed"),
            )
            holders.append((error, closer))
            raise error

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        with pytest.raises(TimeoutError, match="read timed out"):
            transport.send("GET", "https://gitea.example.com/x")
        holders[0][1].assert_called_once()

    def test_a_streamed_http_error_body_read_failure_still_closes_the_wrapper(self) -> None:
        transport = Transport()
        holders: list[tuple[urllib.error.HTTPError, unittest.mock.Mock]] = []

        def opener(request: Any, timeout: int) -> Any:
            error, closer = http_error(read_error=TimeoutError("read timed out"))
            holders.append((error, closer))
            raise error

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        response = transport.send("GET", "https://gitea.example.com/x", stream=True)
        assert response.status == 404
        assert response.stream is holders[0][0]
        with pytest.raises(TimeoutError, match="read timed out"):
            response.read_all()
        holders[0][1].assert_called_once()
        assert response.stream is None

    def test_a_streamed_http_error_body_read_success_closes_the_wrapper(self) -> None:
        transport = Transport()
        holders: list[tuple[urllib.error.HTTPError, unittest.mock.Mock]] = []

        def opener(request: Any, timeout: int) -> Any:
            error, closer = http_error()
            holders.append((error, closer))
            raise error

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        response = transport.send("GET", "https://gitea.example.com/x", stream=True)
        error, closer = holders[0]
        assert response.status == 404
        assert response.body == b""
        assert response.stream is error
        closer.assert_not_called()
        assert response.read_all() == b"nope"
        closer.assert_called_once()
        assert response.stream is None

    def test_streamed_http_error_cleanup_failure_does_not_mask_a_successful_read(self) -> None:
        transport = Transport()
        holders: list[tuple[urllib.error.HTTPError, unittest.mock.Mock]] = []

        def opener(request: Any, timeout: int) -> Any:
            error, closer = http_error(close_error=OSError("close failed"))
            holders.append((error, closer))
            raise error

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        response = transport.send("GET", "https://gitea.example.com/x", stream=True)
        assert response.read_all() == b"nope"
        assert response.stream is None
        holders[0][1].assert_called_once()

    def test_streamed_http_error_cleanup_failure_does_not_mask_a_read_error(self) -> None:
        transport = Transport()
        holders: list[tuple[urllib.error.HTTPError, unittest.mock.Mock]] = []

        def opener(request: Any, timeout: int) -> Any:
            error, closer = http_error(
                read_error=TimeoutError("read timed out"),
                close_error=OSError("close failed"),
            )
            holders.append((error, closer))
            raise error

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        response = transport.send("GET", "https://gitea.example.com/x", stream=True)
        with pytest.raises(TimeoutError, match="read timed out"):
            response.read_all()
        assert response.stream is None
        holders[0][1].assert_called_once()

    def test_an_unreachable_instance_is_a_structured_failure(self) -> None:
        transport = Transport()

        def opener(request: Any, timeout: int) -> Any:
            raise urllib.error.URLError("name resolution failed")

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        with pytest.raises(GaxiError) as caught:
            transport.send("GET", "https://gitea.example.com/x")
        assert "cannot reach" in caught.value.message
        assert caught.value.details == [("request", "GET https://gitea.example.com/x")]

    def test_a_protocol_failure_is_structured_too(self) -> None:
        transport = Transport()

        def opener(request: Any, timeout: int) -> Any:
            raise http.client.BadStatusLine("garbage")

        transport._opener.open = opener  # type: ignore[method-assign, assignment]
        with pytest.raises(GaxiError) as caught:
            transport.send("GET", "https://gitea.example.com/x")
        assert "cannot reach" in caught.value.message

    def test_redirects_are_never_followed_by_the_transport(self) -> None:
        assert _NoRedirect().redirect_request(None, None, 302, "", None, "") is None


class RecordingTransportTest(unittest.TestCase):
    def test_running_out_of_scripted_responses_is_a_failure(self) -> None:
        with pytest.raises(GaxiError) as caught:
            RecordingTransport().send("GET", "https://gitea.example.com/x")
        assert "no scripted response" in caught.value.message

    def test_a_streamed_reply_is_wrapped_in_a_handle(self) -> None:
        transport = RecordingTransport([Response(200, [], body=b"payload")])
        response = transport.send("GET", "https://gitea.example.com/x", stream=True)
        assert response.body == b""
        assert response.read_all() == b"payload"
