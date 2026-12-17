"""Streamable HTTP MCP and interactive OAuth for a registered public client."""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import time
import urllib.error
import urllib.parse as url
import urllib.request as http
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

from .mcp_client import MAX_FRAME, PROTOCOL, VERSIONS, MCPError


def endpoint(value: str):
    if not isinstance(value, str) or len(value) > 2048 or re.search(r"[\x00-\x20\x7f\\]", value):
        raise MCPError("invalid MCP HTTP endpoint")
    try:
        parsed = url.urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise MCPError("invalid MCP HTTP port") from exc
    local = parsed.hostname in ("127.0.0.1", "::1")
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or parsed.query
        or port == 0
        or (parsed.scheme != "https" and not (local and parsed.scheme == "http"))
    ):
        raise MCPError("MCP endpoints require HTTPS or HTTP on a loopback IP, without credentials, query or fragment")
    return parsed


def _origin(value):
    p = endpoint(value)
    return p.scheme, p.hostname, p.port or (443 if p.scheme == "https" else 80)


class _NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_HTTP = http.build_opener(http.ProxyHandler({}), _NoRedirect())


def _open(target, timeout, *, data=None, headers=None, method=None):
    req = http.Request(target, data=data, headers=headers or {}, method=method)
    try:
        return _HTTP.open(req, timeout=timeout)
    except urllib.error.HTTPError as exc:
        return exc
    except OSError as exc:
        raise MCPError(f"MCP network operation failed ({type(exc).__name__})") from exc


def _json(response, deadline):
    chunks, size = [], 0
    while True:
        if time.monotonic() > deadline:
            raise MCPError("MCP HTTP response timed out")
        try:
            chunk = response.read1(min(65536, MAX_FRAME + 1 - size))
        except OSError as exc:
            raise MCPError("MCP HTTP response interrupted or timed out") from exc
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
        if size > MAX_FRAME:
            raise MCPError("MCP HTTP response exceeds its size limit")
    return _decode(b"".join(chunks))


def _decode(raw):
    try:
        value = json.loads(raw)
    except (UnicodeError, ValueError) as exc:
        raise MCPError("invalid MCP HTTP JSON response") from exc
    if not isinstance(value, dict):
        raise MCPError("MCP HTTP response must be a JSON object")
    return value


def _sse(response, deadline, mid):
    size, data = 0, []
    while time.monotonic() <= deadline:
        try:
            line = response.readline(MAX_FRAME + 1 - size)
        except OSError as exc:
            raise MCPError("MCP HTTP event stream interrupted or timed out") from exc
        size += len(line)
        if not line or size > MAX_FRAME:
            break
        line = line.rstrip(b"\r\n")
        if line.startswith(b"data:"):
            data.append(line[5:].lstrip(b" "))
        elif not line and data:
            msg = _decode(b"\n".join(data))
            if msg.get("id") == mid:
                return msg
            data.clear()
    raise MCPError("no matching MCP response within the event stream limit")


def _metadata(target, timeout, *, data=None):
    endpoint(target)
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    deadline = time.monotonic() + timeout
    with _open(target, timeout, data=data, headers=headers) as response:
        if response.status != 200:
            raise MCPError(f"MCP OAuth endpoint returned HTTP {response.status}")
        return _json(response, deadline)


def _callback(authorize, parameters, timeout, port):
    values = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # Callback URLs contain one-time authorization codes.

        def setup(self):
            self.request.settimeout(2)
            super().setup()

        def do_GET(self):
            try:
                parsed = url.urlsplit(self.path)
                q = url.parse_qs(parsed.query, max_num_fields=16) if len(self.path) <= 8192 else {}
                valid = parsed.path == "/callback" and q.get("state") == [parameters["state"]]
            except ValueError:
                valid = False
            if valid:
                values.update(q)
            self.send_response(200 if valid else 400)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"Return to Nexora." if valid else b"Invalid OAuth callback.")

    try:
        server = HTTPServer(("127.0.0.1", port), Callback)
    except OSError as exc:
        raise MCPError("could not bind the loopback MCP OAuth callback") from exc
    with server:
        parameters["redirect_uri"] = f"http://127.0.0.1:{server.server_port}/callback"
        if not webbrowser.open(authorize + "?" + url.urlencode(parameters)):
            raise MCPError("could not open the browser for MCP OAuth consent")
        deadline = time.monotonic() + timeout
        while not values and (remaining := deadline - time.monotonic()) > 0:
            server.timeout = remaining
            server.handle_request()
    code = values.get("code", [])
    if "error" in values or len(code) != 1 or not code[0]:
        raise MCPError("MCP OAuth approval was denied or timed out")
    return code[0]


def _authorize(spec, challenge):
    oauth, target, timeout = spec["oauth"], spec["url"], spec["timeout_s"]
    if not oauth:
        raise MCPError("the MCP server requires authorization; configure a public OAuth client")
    if not re.search(r"(?:^|,)\s*Bearer\b", challenge, re.I):
        raise MCPError("the MCP server did not advertise Bearer authorization")
    resource = endpoint(target)
    issuer = oauth["issuer"]
    match = re.search(r'\bresource_metadata="([^"]+)"', challenge, re.I)
    metadata_url = (
        match[1]
        if match
        else url.urlunsplit(
            (resource.scheme, resource.netloc, "/.well-known/oauth-protected-resource" + resource.path, "", "")
        )
    )
    if _origin(metadata_url) != _origin(target):
        raise MCPError("MCP protected resource metadata is outside the configured server origin")
    protected = _metadata(metadata_url, timeout)
    issuers = protected.get("authorization_servers")
    if protected.get("resource") != target or not isinstance(issuers, list) or issuer not in issuers:
        raise MCPError("MCP resource metadata does not match the configured resource and issuer")
    identity = endpoint(issuer)
    path = "/.well-known/oauth-authorization-server" + identity.path.rstrip("/")
    metadata = _metadata(url.urlunsplit((identity.scheme, identity.netloc, path, "", "")), timeout)
    methods = metadata.get("code_challenge_methods_supported")
    if metadata.get("issuer") != issuer or not isinstance(methods, list) or "S256" not in methods:
        raise MCPError("MCP authorization server must match the pinned issuer and support S256 PKCE")
    authorize, token_url = metadata.get("authorization_endpoint"), metadata.get("token_endpoint")
    if _origin(authorize) != _origin(issuer) or _origin(token_url) != _origin(issuer):
        raise MCPError("MCP authorization endpoints must share the configured issuer origin")
    verifier = secrets.token_urlsafe(48)
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params = {
        "response_type": "code",
        "client_id": oauth["client_id"],
        "resource": target,
        "state": secrets.token_urlsafe(32),
        "code_challenge": digest,
        "code_challenge_method": "S256",
    }
    if oauth.get("scope"):
        params["scope"] = oauth["scope"]
    code = _callback(authorize, params, timeout, oauth.get("callback_port", 0))
    body = url.urlencode(
        {
            "grant_type": "authorization_code",
            "client_id": oauth["client_id"],
            "resource": target,
            "redirect_uri": params["redirect_uri"],
            "code": code,
            "code_verifier": verifier,
        }
    ).encode()
    result = _metadata(token_url, timeout, data=body)
    token = result.get("access_token")
    if (
        str(result.get("token_type", "")).lower() != "bearer"
        or not isinstance(token, str)
        or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,16384}", token)
    ):
        raise MCPError("invalid MCP OAuth token response")
    return token


class HttpSession:
    def __init__(self, name, spec, interactive=False):
        self.name, self.spec = name, spec
        self.session_id, self.token, self.protocol = None, None, None
        self.interactive, self.next_id = interactive, 0
        try:
            self.info = self.request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL,
                    "capabilities": {},
                    "clientInfo": {"name": "agentforge-kernel", "version": "1"},
                },
            )
            self.protocol = self.info.get("protocolVersion")
            if self.protocol not in VERSIONS - {"2024-11-05"}:
                raise MCPError(f"{name}: unsupported MCP HTTP protocol version")
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except BaseException:
            self.close()
            raise

    def _headers(self):
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if self.session_id:
            headers["MCP-Session-Id"] = self.session_id
        if self.protocol:
            headers["MCP-Protocol-Version"] = self.protocol
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _send(self, msg):
        body = json.dumps(msg).encode()
        if len(body) > MAX_FRAME:
            raise MCPError(f"{self.name}: MCP HTTP request exceeds its size limit")
        timeout = self.spec["timeout_s"]
        while True:
            deadline = time.monotonic() + timeout
            with _open(self.spec["url"], timeout, data=body, headers=self._headers()) as response:
                if response.status == 401:
                    if self.protocol or self.token or not self.interactive:
                        raise MCPError(f"{self.name}: MCP authorization required; use --oauth for interactive consent")
                    challenge = response.headers.get("WWW-Authenticate", "")
                elif response.status == 202 and "id" not in msg:
                    return None
                elif response.status != 200:
                    raise MCPError(f"{self.name}: MCP HTTP returned {response.status}")
                else:
                    if msg["method"] == "initialize":
                        sid = response.headers.get("MCP-Session-Id")
                        if sid is not None and not re.fullmatch(r"[!-~]{1,1024}", sid):
                            raise MCPError(f"{self.name}: invalid MCP session id")
                        self.session_id = sid
                    if response.headers.get_content_type() == "text/event-stream":
                        return _sse(response, deadline, msg.get("id"))
                    return _json(response, deadline)
            self.token = _authorize(self.spec, challenge)

    def request(self, method, params=None):
        self.next_id += 1
        reply = self._send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params or {}})
        if (
            not reply
            or reply.get("id") != self.next_id
            or reply.get("jsonrpc") != "2.0"
            or "error" in reply
            or not isinstance(reply.get("result"), dict)
        ):
            raise MCPError(f"{self.name}: invalid or failed MCP {method} response")
        return reply["result"]

    def close(self):
        try:
            if self.session_id:
                with _open(self.spec["url"], min(self.spec["timeout_s"], 2), headers=self._headers(), method="DELETE"):
                    pass
        except MCPError:
            pass
        finally:
            self.session_id = self.token = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
