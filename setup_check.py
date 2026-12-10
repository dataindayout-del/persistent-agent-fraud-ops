"""Step 0: prove the account setup works - one agent, one session, one bash command on AgentCore.
Uses the runtime from AWS's account template (stack "claude-managed-agents", output RuntimeArn)."""
import boto3

import cmaclient as cma
from config import AWS_PROFILE, ENDPOINT, MODEL, REGION

aws = boto3.Session(profile_name=AWS_PROFILE, region_name=REGION)
outs = {o["OutputKey"]: o["OutputValue"] for o in
        aws.client("cloudformation").describe_stacks(StackName="claude-managed-agents")["Stacks"][0]["Outputs"]}
api = cma.Api(ENDPOINT, profile=AWS_PROFILE, region=REGION)
agent = cma.ensure_agent(api, "setup-check", {
    "model": MODEL,
    "tools": [{"type": "agent_toolset_20260401", "default_config": {"permission_policy": {"type": "always_allow"}}}]})
session = cma.create_session(api, agent["id"], outs["RuntimeArn"], title="setup-check")
cma.send_message(api, session["id"], "Run `date -u` and `uname -m` with bash and tell me both results in one line.")
status = cma.wait_idle(api, session["id"])
print("\nstop:", (status.get("stop_reason") or {}).get("type", status["type"]))
