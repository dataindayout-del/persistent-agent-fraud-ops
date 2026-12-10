"""Fraud Ops Analyst: shared configuration. All bank data in this project is synthetic."""
import os

REGION = os.environ.get("AWS_REGION", "us-east-1")
# Must resolve to an IAM *role* session (SSO, assumed role, `aws login`); IAM users get 403 from the API.
AWS_PROFILE = os.environ.get("AWS_PROFILE", "default")
# A Bedrock inference profile ID. Bare Claude model names (claude-opus-5-5) are refused by the preview.
MODEL = os.environ.get("FRAUD_OPS_MODEL", "us.anthropic.claude-opus-5-5")
ENDPOINT = f"https://bedrock.{REGION}.amazonaws.com/anthropic/v1"

# Fallback USD per 1M tokens, used only if a session doesn't report its list cost.
# Check current prices on https://aws.amazon.com/bedrock/pricing/
PRICE = {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00}
# The preview has no session budgets, so console.py interrupts a session whose list cost exceeds this.
BUDGET_USD = float(os.environ.get("FRAUD_OPS_BUDGET_USD", "8"))
