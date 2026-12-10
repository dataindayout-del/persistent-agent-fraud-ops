"""AWS Lambda "world engine" + shift starter. Invoked by EventBridge Scheduler or by console.py.

event = {"mode": "shift"}  (default) release the next simulated day, write feedback, start the shift session
event = {"mode": "dream"}                start the nightly memory-consolidation session
event = {"mode": "shift", "day": 3}      (re)run a specific day

S3 layout (bucket from env BUCKET):
  inbox/reference/customers.csv       agent can read
  inbox/day-NN/*.csv                  agent can read
  feedback/day-NN/*.json              agent can read  (verdicts on day NN-1, chargebacks for day NN-2)
  cases/day-NN.json                   agent writes its cases here
  world/truth/day-NN.json             answer key - the agent's role has NO access
  control/config.json, state.json     agent/memory IDs and the day counter - NO agent access
"""
import json
import os
import urllib.error
import urllib.request

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

import world

BUCKET = os.environ["BUCKET"]
URL = os.environ["ENDPOINT_URL"].rstrip("/")
REGION = os.environ["AWS_REGION"]
HEADERS = {"content-type": "application/json", "anthropic-version": "2023-06-01",
           "anthropic-beta": "managed-agents-2026-04-01"}
s3 = boto3.client("s3")


def call(method, path, body):
    data = json.dumps(body).encode()
    req = AWSRequest(method=method, url=f"{URL}/{path}", data=data, headers=HEADERS)
    SigV4Auth(boto3.Session().get_credentials().get_frozen_credentials(), "bedrock", REGION).add_auth(req)
    prepared = urllib.request.Request(req.url, data=data, headers=dict(req.headers), method=method)
    try:
        with urllib.request.urlopen(prepared, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path}: {e.code} {e.read().decode()}") from None


def get_json(key, default=None):
    try:
        return json.loads(s3.get_object(Bucket=BUCKET, Key=key)["Body"].read())
    except s3.exceptions.NoSuchKey:
        return default


def put(key, body):
    s3.put_object(Bucket=BUCKET, Key=key, Body=body if isinstance(body, (bytes, str)) else json.dumps(body, indent=2),
                  ContentType="application/json" if key.endswith(".json") else "text/csv")


def cases_for(day):
    doc = get_json(f"cases/day-{day:02d}.json", {}) or {}
    return doc.get("cases", []) if isinstance(doc, dict) else []


def release(day):
    files, truth = world.generate_day(day)
    if day == 1 or get_json("inbox/reference/_released.json") is None:
        put("inbox/reference/customers.csv", world.customers_csv())
        put("inbox/reference/_released.json", {"released": True})
    for name, body in files.items():
        put(f"inbox/day-{day:02d}/{name}", body)
    put(f"world/truth/day-{day:02d}.json", truth)
    fb = {}
    if day >= 2:
        prev = get_json(f"world/truth/day-{day - 1:02d}.json")
        fb["analyst_verdicts.json"] = world.verdicts(day - 1, cases_for(day - 1), prev)
    if day >= 3:
        prev2 = get_json(f"world/truth/day-{day - 2:02d}.json")
        fb["chargebacks.json"] = world.chargebacks(day - 2, cases_for(day - 2), prev2)
    for name, body in fb.items():
        put(f"feedback/day-{day:02d}/{name}", body)
    return list(fb)


def start_session(cfg, title, prompt, day):
    session = call("POST", "sessions", {
        "agent": cfg["agent_id"], "environment_id": cfg["environment_id"], "title": title,
        "metadata": {"app": "fraud-ops", "day": str(day)},
        "resources": [{"type": "memory_store", "memory_store_id": cfg["memory_store_id"], "access": "read_write",
                       "instructions": "Your fraud-ops playbook and lessons. Read it before working; update it when you learn."}],
    })
    call("POST", f"sessions/{session['id']}/events",
         {"events": [{"type": "user.message", "content": [{"type": "text", "text": prompt}]}]})
    log = get_json("control/sessions.json", []) or []
    log.append({"session_id": session["id"], "title": title, "day": day})
    put("control/sessions.json", log)
    return session["id"]


def shift_prompt(day, feedback_files):
    fb = (f"- New feedback: s3://{BUCKET}/feedback/day-{day:02d}/ ({', '.join(feedback_files)})\n"
          if feedback_files else "- No feedback yet (this is your first shift).\n")
    return (f"Morning shift, simulated day {day} of {world.DAYS} ({world._day_date(day).isoformat()}).\n\n"
            f"- Today's data: s3://{BUCKET}/inbox/day-{day:02d}/ (transactions.csv, account_events.csv)\n"
            f"- Customer reference: s3://{BUCKET}/inbox/reference/customers.csv\n{fb}"
            f"- Your earlier cases: s3://{BUCKET}/cases/\n"
            f"- Write today's cases to: s3://{BUCKET}/cases/day-{day:02d}.json\n\n"
            "Follow the fraud-triage skill. Learn from the feedback first, then investigate today's activity, "
            "request freezes only where the skill says to, write the cases file, and reply with a short shift summary.")


DREAM_PROMPT = ("Nightly memory consolidation. Do not investigate transactions. Read every file in your memory store, "
                "merge duplicate lessons, resolve contradictions in favour of the most recent analyst feedback, delete "
                "stale notes, and keep /playbook.md under 120 lines. Append what you changed and why to /changelog.md. "
                "Reply with a 3-line summary of what changed.")


def handler(event, context):
    event = event or {}
    cfg = get_json("control/config.json")
    if not cfg:
        raise RuntimeError("control/config.json missing - run `python console.py init` first")
    state = get_json("control/state.json", {"next_day": 1}) or {"next_day": 1}
    if event.get("mode") == "dream":
        day = state["next_day"] - 1
        sid = start_session(cfg, f"Dreaming after day {day}", DREAM_PROMPT, day)
        print(f"dream started {sid}")
        return {"mode": "dream", "session_id": sid}
    day = int(event.get("day") or state["next_day"])
    if day > world.DAYS:
        print("simulation finished")
        return {"mode": "shift", "finished": True}
    feedback_files = release(day)
    sid = start_session(cfg, f"Shift day {day}", shift_prompt(day, feedback_files), day)
    put("control/state.json", {"next_day": max(state["next_day"], day + 1)})
    print(f"day {day} released, shift started {sid}")
    return {"mode": "shift", "day": day, "session_id": sid}
