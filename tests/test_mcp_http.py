import base64
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import urlopen

import pytest
from conftest import make_config

from agentforge import mcp_client, mcp_http


@pytest.fixture
def remote(monkeypatch):
    events = []
    grants = {}
    protected = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, status, data=b"", kind="application/json", headers=None):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            for key, value in (headers or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path == "/resource":
                value = protected or {"resource": origin + "/mcp", "authorization_servers": [origin]}
            elif parsed.path == "/.well-known/oauth-authorization-server":
                value = {
                    "issuer": origin,
                    "authorization_endpoint": origin + "/authorize",
                    "token_endpoint": origin + "/token",
                    "code_challenge_methods_supported": ["S256"],
                }
            elif parsed.path == "/authorize":
                params = parse_qs(parsed.query)
                assert params["client_id"] == ["test-client"]
                assert params["resource"] == [origin + "/mcp"]
                assert params["code_challenge_method"] == ["S256"]
                grants["fixture-code"] = params
                location = (
                    params["redirect_uri"][0]
                    + "?"
                    + urlencode(
                        {
                            "code": "fixture-code",
                            "state": params["state"][0],
                        }
                    )
                )
                self.send(302, headers={"Location": location})
                return
            else:
                self.send(404)
                return
            self.send(200, json.dumps(value).encode())

        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            if self.path == "/token":
                params = parse_qs(raw.decode())
                grant = grants.pop(params["code"][0])
                challenge = base64.urlsafe_b64encode(hashlib.sha256(params["code_verifier"][0].encode()).digest())
                assert grant["code_challenge"] == [challenge.decode().rstrip("=")]
                assert params["redirect_uri"] == grant["redirect_uri"]
                assert params["resource"] == grant["resource"]
                self.send(200, b'{"token_type":"Bearer","access_token":"fixture-bearer"}')
                events.append("exchange")
                return
            if self.headers.get("Authorization") != "Bearer fixture-bearer":
                self.send(401, headers={"WWW-Authenticate": f'Bearer resource_metadata="{origin}/resource"'})
                return
            message = json.loads(raw)
            method = message["method"]
            if method != "initialize":
                assert self.headers.get("MCP-Session-Id") == "fixture-session"
                assert self.headers.get("MCP-Protocol-Version") == mcp_client.PROTOCOL
            events.append(method)
            if method == "notifications/initialized":
                self.send(202)
                return
            reply = {"jsonrpc": "2.0", "id": message["id"]}
            if method == "initialize":
                reply["result"] = {"protocolVersion": mcp_client.PROTOCOL}
                self.send(200, json.dumps(reply).encode(), headers={"MCP-Session-Id": "fixture-session"})
            elif method == "tools/list":
                reply["result"] = {
                    "tools": [
                        {"name": "lookup", "annotations": {"readOnlyHint": True}},
                        {"name": "mutate"},
                    ]
                }
                self.send(200, b": ping\n\ndata: " + json.dumps(reply).encode() + b"\n\n", "text/event-stream")
            elif method == "tools/call":
                reply["result"] = {"structuredContent": message["params"]["arguments"]}
                self.send(200, json.dumps(reply).encode())

        def do_DELETE(self):
            assert self.headers.get("MCP-Session-Id") == "fixture-session"
            events.append("delete")
            self.send(204)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        browsers = []

        def visit(target):
            with urlopen(target, timeout=2) as response:
                assert response.read() == b"Return to Nexora."

        def open_browser(target):
            browser = threading.Thread(target=visit, args=(target,), daemon=True)
            browsers.append(browser)
            browser.start()
            return True

        monkeypatch.setattr(mcp_http.webbrowser, "open", open_browser)
        try:
            yield origin, events, protected
        finally:
            for browser in browsers:
                browser.join(2)
            server.shutdown()
            worker.join(2)


def test_http_mcp_oauth_and_lifecycle(repo, remote):
    origin, events, protected = remote
    cfg, ledger = make_config(repo, '\n[permissions]\nmcp="allow"\n')
    ledger.close()
    entry = {"url": origin + "/mcp", "oauth": {"issuer": origin, "client_id": "test-client"}, "timeout_s": 2}
    with pytest.raises(mcp_client.MCPError, match="authorization required"):
        mcp_client.configure(cfg, "register", "remote", entry)
    assert mcp_client.servers(cfg) == {}

    mcp_client.configure(cfg, "register", "remote", entry, interactive=True)
    assert events == ["exchange", "initialize", "notifications/initialized", "tools/list", "delete"]
    result = mcp_client.call_tool(cfg, "remote", "lookup", {"marker": "actual HTTP"}, interactive=True)
    assert result["ok"] and result["read_only"] and json.loads(result["text"]) == {"marker": "actual HTTP"}
    with pytest.raises(mcp_client.MCPError, match="--yes"):
        mcp_client.call_tool(cfg, "remote", "mutate", interactive=True)
    assert events.count("tools/call") == 1 and events.count("delete") == 3
    with pytest.raises(mcp_client.MCPError, match="source code"):
        mcp_client.call_tool(cfg, "remote", "lookup", {"code": "```example```"}, interactive=True)
    mcp_client.configure(cfg, "disable", "remote")
    assert not mcp_client.servers(cfg)["remote"]["enabled"]
    mcp_client.configure(cfg, "rollback", "remote")
    assert mcp_client.servers(cfg)["remote"]["enabled"]

    protected.update(resource=origin + "/mcp", authorization_servers=None)
    with pytest.raises(mcp_client.MCPError, match="does not match"):
        mcp_client.configure(cfg, "register", "remote", entry | {"allow_tools": ["mutate"]}, interactive=True)
    assert mcp_client.servers(cfg)["remote"]["allow_tools"] is None
    assert b"fixture-bearer" not in (cfg.state_dir / "mcp-registrations.sqlite3").read_bytes()


@pytest.mark.parametrize(
    "target", ["http://mcp.example/tools", "https://owner@host/mcp", "https://[bad", "https://host/?token=x"]
)
def test_http_mcp_rejects_unsafe_endpoint_shapes(target):
    with pytest.raises(mcp_client.MCPError):
        mcp_http.endpoint(target)
