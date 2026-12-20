"""MCP client over Streamable HTTP for conformance evaluation.

Uses ``httpx`` to send JSON-RPC requests and observe HTTP status, headers, and
parsed responses, including when a request violates the protocol.

Streamable HTTP handshake (MCP spec, transport rev 2025-06-18):
  1. POST ``initialize`` with ``Accept: application/json, text/event-stream``.
  2. Capture ``Mcp-Session-Id`` from the response headers; echo it on every
     later request.
  3. POST the ``notifications/initialized`` notification (no id) -> 202, no body.
  4. Include ``MCP-Protocol-Version`` on post-init requests.
  5. A request may be answered with ``application/json`` OR ``text/event-stream``
     (SSE); both are handled here.
"""

from __future__ import annotations

import json
import re
import signal
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

DEFAULT_PROTOCOL_VERSION = "2025-06-18"
ACCEPT_HEADER = "application/json, text/event-stream"
CLIENT_INFO = {"name": "mcp-conformance-eval-probe", "version": "0.1"}
_SSE_LINE_ENDING = re.compile(r"\r\n|\r|\n")


def http_origin(url: str, *, require_https: bool = False) -> tuple[str, str, int] | None:
    """Return the origin of an absolute HTTP URL without credentials or a fragment."""
    if not url or any(ord(char) <= 32 or char in "\\#\x7f" for char in url):
        return None
    try:
        parts = urlsplit(url)
        schemes = ("https",) if require_https else ("http", "https")
        if parts.scheme in schemes and parts.hostname and parts.username is None and parts.port != 0:
            return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        pass
    return None


@dataclass
class RpcResponse:
    """Result of a single POST to the MCP endpoint.

    ``message`` is the parsed JSON-RPC object (from a plain JSON body, or the SSE
    ``data:`` frame whose id matches the request), or ``None`` when the body is
    empty (e.g. a 202 to a notification) or unparseable.
    """

    status_code: int
    headers: dict[str, str]
    content_type: str
    message: dict[str, Any] | list[Any] | None
    notification_body_present: bool = False


def tools_list_error(response: RpcResponse) -> str | None:
    """Describe an unusable tools/list response. An empty tools array is valid."""
    if response.status_code != 200:
        return f"tools/list returned HTTP {response.status_code}, expected 200"
    message = response.message
    if not isinstance(message, dict):
        return "tools/list did not return a JSON-RPC object"
    if "error" in message:
        return f"tools/list returned a JSON-RPC error: {message.get('error')!r}"
    result = message.get("result")
    tools = result.get("tools") if isinstance(result, dict) else None
    if not isinstance(tools, list):
        return "tools/list result has no well-formed 'tools' array"
    if any(not isinstance(tool, dict) for tool in tools):
        return "tools/list 'tools' array contains a non-object entry"
    return None


def _parse_sse_messages(lines: Iterable[str]) -> Iterator[dict[str, Any] | list[Any]]:
    """Decode one JSON-RPC message per complete SSE event."""
    data: list[str] = []
    for line in lines:
        if line == "data" or line.startswith("data:"):
            data.append(line.partition(":")[2].removeprefix(" "))
        elif not line and data:
            payload = "\n".join(data)
            data.clear()
            try:
                message = json.loads(payload)
            except json.JSONDecodeError:
                continue
            if isinstance(message, (dict, list)):
                yield message


def _iter_sse_lines(response: httpx.Response, deadline: float) -> Iterator[str]:
    """Split streamed text on SSE line endings, including CRLF across chunks."""
    fragments: list[str] = []
    previous_chunk_ended_in_cr = False
    for chunk in response.iter_text():
        if time.monotonic() >= deadline:
            raise MCPConnectionError("Timed out waiting for the matching JSON-RPC response on the SSE stream.")
        if previous_chunk_ended_in_cr:
            chunk = chunk.removeprefix("\n")
        previous_chunk_ended_in_cr = chunk.endswith("\r")
        lines = _SSE_LINE_ENDING.split(chunk)
        fragments.append(lines[0])
        if len(lines) > 1:
            yield "".join(fragments)
            yield from lines[1:-1]
            fragments = [lines[-1]]


def _read_sse_response(response: httpx.Response, request_id: Any, deadline: float) -> dict[str, Any] | None:
    for message in _parse_sse_messages(_iter_sse_lines(response, deadline)):
        # Skip server notifications and requests interleaved with the reply.
        if isinstance(message, dict) and "id" in message and "method" not in message:
            if str(message["id"]) == str(request_id):
                return message
    return None


class MCPConnectionError(RuntimeError):
    """Raised when a request cannot complete due to a connection error or timeout."""


class ProbeDeadlineExceeded(MCPConnectionError):
    """The probe must stop making requests and write its results."""


class MCPClient:
    """Small stateful client for one MCP server endpoint."""

    def __init__(
        self,
        endpoint_url: str,
        *,
        timeout: float = 30.0,
        protocol_version: str = DEFAULT_PROTOCOL_VERSION,
        probe_deadline: float | None = None,
        access_token: str | None = None,
    ) -> None:
        self.endpoint_url = endpoint_url
        self.timeout = timeout
        self.probe_deadline = probe_deadline
        self.protocol_version = protocol_version
        self.negotiated_version: str | None = None
        self.session_id: str | None = None
        self._access_token = access_token
        self._client = httpx.Client(timeout=timeout)

    # -- context management -------------------------------------------------
    def __enter__(self) -> MCPClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    @contextmanager
    def _within_probe_deadline(self) -> Iterator[None]:
        """Bound the whole request in the Linux probe's main thread."""
        if self.probe_deadline is None:
            yield
            return

        def expire(*_: object) -> None:
            raise ProbeDeadlineExceeded("Probe deadline reached. Reserving time to write reports.")

        remaining = self.probe_deadline - time.monotonic()
        if remaining <= 0:
            expire()
        previous_handler = signal.signal(signal.SIGALRM, expire)
        try:
            signal.setitimer(signal.ITIMER_REAL, remaining)
            yield
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous_handler)

    # -- low-level POST -----------------------------------------------------
    def post(
        self,
        body: Any,
        *,
        include_session: bool = True,
        include_version: bool = True,
        read_body: bool = True,
    ) -> RpcResponse:
        """POST a JSON-encoded payload and return the parsed response.

        Raises :class:`MCPConnectionError` on connection errors or timeouts.
        """
        headers = {"Accept": ACCEPT_HEADER, "Content-Type": "application/json"}
        if self._access_token is not None:
            headers["Authorization"] = f"Bearer {self._access_token}"
        if include_version:
            headers["MCP-Protocol-Version"] = self.negotiated_version or self.protocol_version
        if include_session and self.session_id:
            headers["Mcp-Session-Id"] = self.session_id

        content = json.dumps(body)
        request_id = body.get("id") if isinstance(body, dict) else None
        deadline = time.monotonic() + self.timeout
        try:
            with (
                self._within_probe_deadline(),
                self._client.stream("POST", self.endpoint_url, content=content, headers=headers) as resp,
            ):
                content_type = resp.headers.get("content-type", "")
                notification_body_present = False
                if not read_body:
                    message = None
                elif request_id is None:
                    # The notification response is valid only if the body is empty.
                    notification_body_present = bool(next(resp.iter_bytes(), b""))
                    message = None
                elif "text/event-stream" in content_type:
                    message = _read_sse_response(resp, request_id, deadline)
                else:
                    resp.read()
                    try:
                        message = json.loads(resp.text)
                    except json.JSONDecodeError:
                        message = None

                return RpcResponse(
                    status_code=resp.status_code,
                    headers=dict(resp.headers),
                    content_type=content_type,
                    message=message,
                    notification_body_present=notification_body_present,
                )
        except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as exc:
            raise MCPConnectionError(str(exc)) from exc

    # -- plain GET (non-JSON-RPC, e.g. fetching an OpenAPI contract) ---------
    def get(self, url: str, *, follow_redirects: bool = True) -> tuple[int, str, str]:
        """GET ``url`` and return ``(status_code, content_type, text)``.

        A plain HTTP GET, not a JSON-RPC call - used to fetch side artifacts such
        as an OpenAPI contract. Raises :class:`MCPConnectionError` when the host
        cannot be reached at all; a non-2xx status is returned normally so the
        caller can decide what it means.
        """
        headers = {"Accept": "application/json, application/yaml, text/yaml, */*"}
        try:
            with self._within_probe_deadline():
                resp = self._client.get(url, headers=headers, follow_redirects=follow_redirects)
        except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as exc:
            raise MCPConnectionError(str(exc)) from exc
        return resp.status_code, resp.headers.get("content-type", ""), resp.text

    # -- MCP protocol helpers ----------------------------------------------
    def initialize(
        self, *, request_id: Any = 1, params: dict[str, Any] | None = None, read_body: bool = True
    ) -> RpcResponse:
        """Send the ``initialize`` request and capture session id + negotiated version."""
        body = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "initialize",
            "params": params
            or {
                "protocolVersion": self.protocol_version,
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            },
        }
        # No Mcp-Session-Id yet, and MCP-Protocol-Version is a post-init header
        # (the version is negotiated via the params body here).
        resp = self.post(body, include_session=False, include_version=False, read_body=read_body)
        # Session id lives in the response headers (case-insensitive).
        for key, value in resp.headers.items():
            if key.lower() == "mcp-session-id":
                self.session_id = value
                break
        result = resp.message.get("result") if isinstance(resp.message, dict) else None
        version = result.get("protocolVersion") if isinstance(result, dict) else None
        self.negotiated_version = (
            version if isinstance(version, str) and version.isascii() and version == self.protocol_version else None
        )
        return resp

    def send_initialized(self) -> RpcResponse:
        """Send the ``notifications/initialized`` notification (expects 202, empty body)."""
        return self.post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def list_tools(self, *, request_id: Any = 2, cursor: str | None = None) -> RpcResponse:
        params: dict[str, Any] = {"cursor": cursor} if cursor else {}
        return self.post({"jsonrpc": "2.0", "id": request_id, "method": "tools/list", "params": params})

    def call_tool(self, name: str, arguments: dict[str, Any], *, request_id: int) -> RpcResponse:
        return self.post(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )

    def list_all_tools(
        self, *, max_pages: int = 50
    ) -> tuple[list[dict[str, Any]], Literal["complete", "error", "incomplete"], str]:
        """Return collected tools, discovery status, and a reason if discovery stopped early."""
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()
        for page in range(1, max_pages + 1):
            try:
                response = self.list_tools(request_id=page + 1, cursor=cursor)
            except MCPConnectionError as exc:
                if page == 1:
                    raise
                return tools, "incomplete", f"Could not read tools/list page {page}: {exc}"

            if response.status_code == 429:
                return tools, "incomplete", f"tools/list page {page} returned HTTP 429."

            error = tools_list_error(response)
            if error:
                return tools, "error", f"Page {page}: {error}"

            message = response.message
            assert isinstance(message, dict)  # Validated above.
            result = message["result"]
            tools.extend(result["tools"])
            cursor = result.get("nextCursor")
            if cursor is None or cursor == "":
                return tools, "complete", ""
            if not isinstance(cursor, str):
                return tools, "error", f"tools/list page {page} returned a non-string nextCursor."
            if cursor in seen_cursors:
                return tools, "error", f"tools/list page {page} repeated a nextCursor."
            seen_cursors.add(cursor)

        return tools, "incomplete", f"tools/list still has more pages after the {max_pages}-page limit."
