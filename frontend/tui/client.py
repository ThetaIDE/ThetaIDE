"""A small async MCP client for ThetaIDE's server (plugins/theta_mcp/server.py).

The server speaks Streamable HTTP in its simplest form: one JSON-RPC message per POST to /mcp, one JSON reply, a
session id from `initialize`, and a bearer token on every request. Beside MCP it serves GET /mcp/activity (a
long-polled log of every client's tool calls) and, on the daemon, /mcp/approvals and /mcp/shutdown.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

CLIENT_INFO = {"name": "thetaide-tui", "title": "ThetaIDE TUI", "version": "0.2.0"}
PROTOCOL_VERSION = "2025-06-18"
# Changes wait for the user's approval, and wait_for_runs waits up to 50 s: be patient.
CALL_TIMEOUT = 15 * 60.0
REQUEST_TIMEOUT = 30.0


@dataclass
class Endpoint:
    url: str
    token: str
    # Only the daemon has one: it lets this client approve or reject agents' changes.
    approver_token: str | None = None


@dataclass
class ToolOutcome:
    content: list[dict[str, Any]] = field(default_factory=list)
    is_error: bool = False

    @property
    def text(self) -> str:
        return "\n".join(c.get("text", "") for c in self.content if c.get("type") == "text")

    def json(self) -> Any:
        """The text result as JSON when it is JSON (most are), else None."""
        text = self.text.strip()
        if not text.startswith(("{", "[")):
            return None
        try:
            return json.loads(text)
        except ValueError:
            return None


class McpError(Exception):
    def __init__(self, message: str, status: int | None = None, code: int | None = None):
        super().__init__(message)
        self.status = status
        self.code = code


def http_error(status: int) -> McpError:
    if status == 401:
        return McpError("ThetaIDE refused the token. Its server may have restarted with a new one.", 401)
    if status == 403:
        return McpError("ThetaIDE refused this request (Host or Origin).", 403)
    return McpError(f"HTTP {status} from ThetaIDE's MCP server.", status)


class McpClient:
    def __init__(self, endpoint: Endpoint, transport: httpx.AsyncBaseTransport | None = None):
        self.endpoint = endpoint
        self.session: str | None = None
        self.server_name = ""
        self.instructions = ""
        self._next_id = 1
        self._http = httpx.AsyncClient(transport=transport, timeout=REQUEST_TIMEOUT)

    @property
    def base(self) -> str:
        return self.endpoint.url.rstrip("/")

    # ── MCP ──────────────────────────────────────────────────

    async def connect(self) -> None:
        self.session = None
        result = await self._send("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": CLIENT_INFO,
        }) or {}
        info = result.get("serverInfo") or {}
        self.server_name = info.get("title") or info.get("name") or ""
        self.instructions = result.get("instructions") or ""
        await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    async def list_tools(self) -> list[dict[str, Any]]:
        result = await self._request("tools/list", {})
        return list((result or {}).get("tools") or [])

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> ToolOutcome:
        result = await self._request("tools/call", {"name": name, "arguments": arguments or {}}, CALL_TIMEOUT) or {}
        return ToolOutcome(list(result.get("content") or []), bool(result.get("isError")))

    async def call_json(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        """A tool's JSON result; its text in an McpError when the tool failed."""
        outcome = await self.call_tool(name, arguments)
        if outcome.is_error:
            raise McpError(outcome.text or f"{name} failed.")
        return outcome.json()

    async def close(self) -> None:
        if self.session:
            try:
                await self._http.delete(self.endpoint.url, headers=self._headers(), timeout=2.0)
            except httpx.HTTPError:
                pass  # the server may already be gone
            self.session = None
        await self._http.aclose()

    # ── Beside MCP ───────────────────────────────────────────

    async def activity(self, since: int, wait: float) -> dict[str, Any]:
        """Activity after `since`, waiting up to `wait` seconds for some."""
        response = await self._get(f"{self.base}/activity", {"since": since, "wait": wait}, self.endpoint.token, wait + 15)
        if response.status_code == 404:
            raise McpError("This ThetaIDE's MCP server has no activity feed. Update the Theta MCP Server plugin.", 404)
        if response.is_error:
            raise http_error(response.status_code)
        return response.json()

    async def call_detail(self, call: int) -> dict[str, Any] | None:
        """One recent call's whole arguments and result (the feed keeps 300 characters). None: forgotten."""
        response = await self._get(f"{self.base}/activity/call", {"call": call}, self.endpoint.token)
        if response.status_code == 404:
            return None
        if response.is_error:
            raise http_error(response.status_code)
        return response.json()

    async def approvals(self, version: int, wait: float) -> dict[str, Any]:
        """Pending approvals once they differ from `version` (or `wait` runs out). Daemon only."""
        response = await self._get(f"{self.base}/approvals", {"version": version, "wait": wait},
                                   self.endpoint.approver_token or "", wait + 15)
        if response.is_error:
            raise http_error(response.status_code)
        return response.json()

    async def decide(self, approval_id: str, approve: bool) -> bool:
        """Approve or reject a pending change. False when it was already decided or expired."""
        response = await self._approver_post("/approvals", {"id": approval_id, "approve": approve})
        if response.status_code == 404:
            return False
        if response.is_error:
            raise http_error(response.status_code)
        return True

    async def shutdown(self) -> bool:
        """Ask the daemon to stop. False when this server offers no shutdown (a window, an older plugin)."""
        if not self.endpoint.approver_token:
            return False
        response = await self._approver_post("/shutdown", {})
        if response.status_code == 404:
            return False
        if response.is_error:
            raise http_error(response.status_code)
        return True

    # ── Plumbing ─────────────────────────────────────────────

    async def _get(self, url: str, params: dict[str, Any], token: str, timeout: float = REQUEST_TIMEOUT) -> httpx.Response:
        try:
            return await self._http.get(url, params=params, headers={"Authorization": f"Bearer {token}"}, timeout=timeout)
        except httpx.HTTPError as error:
            raise McpError(f"ThetaIDE's MCP server is not reachable at {url} ({type(error).__name__}).") from error

    async def _approver_post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.endpoint.approver_token or ''}", "Content-Type": "application/json"}
        try:
            return await self._http.post(self.base + path, json=body, headers=headers)
        except httpx.HTTPError as error:
            raise McpError(f"ThetaIDE's MCP server is not reachable ({type(error).__name__}).") from error

    async def _request(self, method: str, params: Any, timeout: float = REQUEST_TIMEOUT) -> Any:
        """A request in this session; a server that restarted (unknown session) is joined again once."""
        if not self.session:
            await self.connect()
        try:
            return await self._send(method, params, timeout)
        except McpError as error:
            if error.status != 404:
                raise
            await self.connect()
            return await self._send(method, params, timeout)

    async def _send(self, method: str, params: Any, timeout: float = REQUEST_TIMEOUT) -> Any:
        message = {"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params}
        self._next_id += 1
        reply = await self._post(message, timeout)
        if reply is None:
            raise McpError(f"No reply to {method}.")
        if reply.get("error"):
            error = reply["error"]
            raise McpError(error.get("message") or "Unknown error", code=error.get("code"))
        return reply.get("result")

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.endpoint.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": PROTOCOL_VERSION,
        }
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        return headers

    async def _post(self, message: dict[str, Any], timeout: float = REQUEST_TIMEOUT) -> dict[str, Any] | None:
        try:
            response = await self._http.post(self.endpoint.url, content=json.dumps(message),
                                             headers=self._headers(), timeout=timeout)
        except httpx.HTTPError as error:
            raise McpError(f"ThetaIDE's MCP server is not reachable at {self.endpoint.url} "
                           f"({type(error).__name__}).") from error
        session = response.headers.get("Mcp-Session-Id")
        if session:
            self.session = session
        if response.status_code == 202:
            return None
        if response.status_code == 404 and self.session and message.get("method") != "initialize":
            self.session = None
            raise McpError("The server restarted.", 404)
        text = response.text
        if response.is_error and not text:
            raise http_error(response.status_code)
        try:
            return json.loads(text)
        except ValueError:
            raise McpError(f"The server sent something that is not JSON (HTTP {response.status_code}).",
                           response.status_code) from None
