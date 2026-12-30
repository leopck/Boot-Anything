"""Let an AI assistant that only starts programs, such as Claude Desktop, use Boot-Anything's /mcp.

    BOOT_ANYTHING_AI_TOKEN=token python3 mcp_stdio.py http://192.168.1.20:8080/mcp

It reads one JSON-RPC message per line from standard input, sends each one to the server with the
token and the headers that MCP asks for, and writes the server's answers to standard output. It needs
Python 3.9 or newer and nothing else, not even the rest of Boot-Anything, so this one file can be
copied to any PC.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
from typing import Any

TOKEN_VARIABLE = "BOOT_ANYTHING_AI_TOKEN"
TIMEOUT_S = 60
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
NAMED_METHODS = {"tools/call": "name", "resources/read": "uri", "prompts/get": "name"}
INTERNAL_ERROR = -32603


def header_value(text: str) -> str:
    """A value for Mcp-Name: as it is if a header can carry it, otherwise Base64 as MCP describes."""
    is_plain = text.isascii() and text.isprintable() and text == text.strip()
    if is_plain and not (text.startswith("=?base64?") and text.endswith("?=")):
        return text
    return f"=?base64?{base64.b64encode(text.encode()).decode()}?="


class Bridge:
    """Sends messages to one Boot-Anything server, and remembers the version that an initialize agreed on."""

    def __init__(self, url: str, token: str) -> None:
        self._url = url
        self._token = token
        self._version: str | None = None

    def _headers(self, message: dict[str, Any]) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._token}", "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        params = message.get("params")
        params = params if isinstance(params, dict) else {}
        meta = params.get("_meta")
        meta = meta if isinstance(meta, dict) else {}
        version = meta.get(VERSION_KEY) or self._version
        if isinstance(version, str):
            headers["MCP-Protocol-Version"] = version
        method = message.get("method")
        if isinstance(method, str):
            headers["Mcp-Method"] = method
            name = params.get(NAMED_METHODS.get(method, ""))
            if isinstance(name, str):
                headers["Mcp-Name"] = header_value(name)
        return headers

    def send(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """The answer to write for `message`, or None for a notification."""
        request = urllib.request.Request(self._url, json.dumps(message).encode(), self._headers(message))
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
                body = response.read()
        except urllib.error.HTTPError as error:
            body = error.read()
            if not _is_json_rpc(body):
                return _error(message, f"Boot-Anything answered {error.code} {error.reason}.")
        except (urllib.error.URLError, OSError) as error:
            return _error(message, f"Boot-Anything cannot be reached at {self._url}: {error}")
        if "id" not in message:
            return None
        answer = json.loads(body)
        answer["id"] = message["id"]
        if message.get("method") == "initialize" and isinstance(answer.get("result"), dict):
            self._version = answer["result"].get("protocolVersion")
        return answer


def _is_json_rpc(body: bytes) -> bool:
    try:
        return isinstance(json.loads(body), dict)
    except ValueError:
        return False


def _error(message: dict[str, Any], text: str) -> dict[str, Any] | None:
    if "id" not in message:
        return None
    return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": INTERNAL_ERROR, "message": text}}


def main(arguments: list[str]) -> int:
    token = os.environ.get(TOKEN_VARIABLE, "")
    if len(arguments) != 1 or not arguments[0].startswith(("http://", "https://")) or not token:
        print(f"Usage: {TOKEN_VARIABLE}=token python3 mcp_stdio.py http://SERVER:8080/mcp", file=sys.stderr)
        return 2
    bridge = Bridge(arguments[0], token)
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            print(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}),
                  flush=True)
            continue
        answer = bridge.send(message) if isinstance(message, dict) else None
        if answer is not None:
            print(json.dumps(answer), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
