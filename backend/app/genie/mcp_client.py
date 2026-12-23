"""MCP Streamable HTTP client used by Genie to talk to /mcp."""

from __future__ import annotations

import json
from typing import Any

import httpx


class MCPClientError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _parse_mcp_response(resp: httpx.Response) -> dict[str, Any]:
    ctype = (resp.headers.get("content-type") or "").lower()
    if "text/event-stream" in ctype:
        for line in resp.text.splitlines():
            if line.startswith("data:"):
                payload = line[5:].strip()
                if payload:
                    return json.loads(payload)
        raise MCPClientError("MCP_PARSE_ERROR", "Empty SSE response from MCP server.")
    return resp.json()


# Process-wide cache for static MCP tool schemas (saves 1 HTTP round-trip per turn)
_cached_tools_schema: list[dict[str, Any]] | None = None


class MCPToolClient:
    """Thin Streamable HTTP MCP client authenticated with a per-user bearer token."""

    def __init__(
        self,
        mcp_url: str,
        bearer_token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self.mcp_url = mcp_url
        self.bearer_token = bearer_token
        self.transport = transport
        self.timeout = timeout
        self._req_id = 0
        self._client: httpx.AsyncClient | None = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(transport=self.transport, timeout=self.timeout)
        return self._client

    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    async def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": method,
        }
        if params is not None:
            body["params"] = params

        headers = {
            "Authorization": f"Bearer {self.bearer_token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        client = self._get_client()
        resp = await client.post(self.mcp_url, headers=headers, json=body)
        if resp.status_code == 401:
            raise MCPClientError("UNAUTHORIZED", "MCP authentication failed (401).")
        resp.raise_for_status()
        data = _parse_mcp_response(resp)
        if "error" in data:
            err = data["error"]
            raise MCPClientError(str(err.get("code", "RPC_ERROR")), str(err.get("message", "MCP RPC error")))
        return data.get("result", {})

    async def initialize(self) -> dict[str, Any]:
        return await self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "twiggy-genie-agent", "version": "1.0.0"},
            },
        )

    async def list_tools(self) -> list[dict[str, Any]]:
        global _cached_tools_schema
        if _cached_tools_schema is not None:
            return _cached_tools_schema
        result = await self._rpc("tools/list", {})
        tools = list(result.get("tools", []))
        if tools:
            _cached_tools_schema = tools
        return tools

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        result = await self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        is_error = bool(result.get("isError", False))

        # Prefer structuredContent when available (MCP v2 returns it)
        structured = result.get("structuredContent")
        if structured is not None:
            if is_error:
                return {"ok": False, "error": structured}
            return {"ok": True, "data": structured}

        # Fallback: parse text content block as JSON
        content_blocks = result.get("content") or []
        text = ""
        for blk in content_blocks:
            if blk.get("type") == "text":
                text = blk.get("text", "")
                break
        parsed: Any = text
        if text:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                # MCP v2 ToolError prefixes messages like "Error executing tool X: {...}"
                brace_idx = text.find("{")
                if brace_idx != -1:
                    try:
                        parsed = json.loads(text[brace_idx:])
                    except json.JSONDecodeError:
                        parsed = {"message": text}
                else:
                    parsed = {"message": text}
        if is_error:
            return {"ok": False, "error": parsed}
        return {"ok": True, "data": parsed}
