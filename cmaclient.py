"""A small client for the Claude Managed Agents API on Amazon Bedrock (preview).

Requests are SigV4-signed (service "bedrock") with the caller's AWS credentials. The API accepts
IAM *role* sessions only; requests signed by an IAM user get 403.
Docs: https://docs.aws.amazon.com/bedrock/latest/userguide/claude-managed-agents-bedrock.html
"""
import hashlib
import json
import time
import urllib.error
import urllib.request

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

API_HEADERS = {
    "content-type": "application/json",
    "anthropic-version": "2023-06-01",
    "anthropic-beta": "managed-agents-2026-04-01",
}
SESSION_ROLE_NAME = "ClaudeManagedAgentsSessionRole"   # created by AWS's cma-account.yaml template
RETRYABLE = (429, 500, 502, 503, 529)


class ApiError(RuntimeError):
    def __init__(self, method, path, status, body):
        super().__init__(f"{method} {path}: {status} {body}")
        self.status = status


class Api:
    def __init__(self, endpoint, profile=None, region=None):
        self.endpoint = endpoint.rstrip("/")
        self.aws = boto3.Session(profile_name=profile, region_name=region)
        self.region = self.aws.region_name

    def _signed(self, method, path, body):
        data = None if body is None else json.dumps(body).encode()
        req = AWSRequest(method=method, url=f"{self.endpoint}/{path}", data=data, headers=dict(API_HEADERS))
        SigV4Auth(self.aws.get_credentials().get_frozen_credentials(), "bedrock", self.region).add_auth(req)
        return urllib.request.Request(req.url, data=data, headers=dict(req.headers), method=method)

    def call(self, method, path, body=None, tries=5):
        """One API call; returns the decoded JSON (or {}). Retries only throttling and server errors."""
        for attempt in range(tries):
            try:
                with urllib.request.urlopen(self._signed(method, path, body), timeout=60) as resp:
                    raw = resp.read()
                    return json.loads(raw) if raw else {}
            except urllib.error.HTTPError as e:
                detail = e.read().decode(errors="replace")
                if e.code not in RETRYABLE or attempt == tries - 1:
                    raise ApiError(method, path, e.code, detail) from None
            time.sleep(min(2 ** attempt, 20))

    def pages(self, path):
        """Every item of a paginated list endpoint."""
        items, page = [], None
        while True:
            sep = "&" if "?" in path else "?"
            r = self.call("GET", path + (f"{sep}page={page}" if page else ""))
            items += r.get("data", [])
            page = r.get("next_page")
            if not page:
                return items

    def events(self, session_id):
        return self.pages(f"sessions/{session_id}/events?limit=1000")

    def session_role_arn(self):
        account = self.aws.client("sts").get_caller_identity()["Account"]
        return f"arn:aws:iam::{account}:role/{SESSION_ROLE_NAME}"


def log(msg):
    print(f"* {msg}", flush=True)


def ensure_agent(api, name, config):
    """Reuse an agent whose configuration matches, or create one. The config hash is part of the name,
    so changing the model, prompt or tools creates a new agent instead of silently reusing an old one."""
    body = {"execution_identity": {"type": "aws_role", "role_arn": api.session_role_arn()}, **config}
    full = f"{name} {hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()[:8]}"
    for agent in api.pages("agents?limit=100"):
        if agent.get("name") == full and not agent.get("archived_at"):
            log(f"reusing agent {full}: {agent['id']}")
            return agent
    agent = api.call("POST", "agents", {"name": full, **body})
    log(f"created agent {full}: {agent['id']}")
    return agent


def create_session(api, agent_id, environment_id, title=None, resources=None, metadata=None):
    body = {"agent": agent_id, "environment_id": environment_id}
    body.update({k: v for k, v in (("title", title), ("resources", resources), ("metadata", metadata)) if v})
    session = api.call("POST", "sessions", body)
    log(f"created session {session['id']}")
    return session


def send_message(api, session_id, text):
    api.call("POST", f"sessions/{session_id}/events",
             {"events": [{"type": "user.message", "content": [{"type": "text", "text": text}]}]})


def _text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return json.dumps(content)


def show(event):
    """One readable line per event."""
    kind = event.get("type", "?")
    if kind in ("agent.tool_use", "agent.custom_tool_use", "agent.mcp_tool_use"):
        inp = event.get("input", {})
        detail = inp.get("command") if isinstance(inp, dict) and "command" in inp else json.dumps(inp)
        return f"{kind} {event.get('name')}: {' '.join(str(detail).split())[:400]}"
    if kind.endswith("tool_result"):
        err = " (error)" if event.get("is_error") else ""
        return f"{kind}{err}: {' '.join(_text(event.get('content')).split())[:300]}"
    if kind in ("agent.message", "user.message"):
        return f"{kind}: {_text(event.get('content'))}"
    if kind == "session.status_idle" and event.get("stop_reason"):
        return f"{kind}: {json.dumps(event['stop_reason'])}"
    if kind == "session.error":
        return f"{kind}: {json.dumps(event.get('error', event))}"
    return kind


def wait_idle(api, session_id, timeout=900, quiet=False):
    """Poll a session until it goes idle (or terminates); print events as they arrive. Returns the last status event."""
    seen, t0 = set(), time.time()
    while time.time() - t0 < timeout:
        evs = api.events(session_id)
        for e in evs:
            if e["id"] not in seen:
                seen.add(e["id"])
                if not quiet and not e.get("type", "").startswith("span."):
                    print("  " + show(e), flush=True)
        status = next((e for e in reversed(evs) if not e.get("session_thread_id")
                       and e.get("type", "").startswith("session.status")), None)
        if status and status["type"] in ("session.status_idle", "session.status_terminated"):
            return status
        time.sleep(3)
    raise TimeoutError(f"session {session_id} still running after {timeout}s")
