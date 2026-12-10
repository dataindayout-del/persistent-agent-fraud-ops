# Tool-runner image for the Fraud Ops agent's AgentCore Runtime (Linux ARM64 only).
# Copy-only (no RUN steps), so it builds for ARM64 on any host without emulation:
# build.sh downloads the ARM64 Python wheels on the host into deps/.
#
# cma-tool-runner is NOT in this repo: it comes from AWS's claude-managed-agents-tool-runner.zip
# (bin/cma-tool-runner-linux-arm64). See README.md, "Prerequisites".
FROM --platform=linux/arm64 public.ecr.aws/docker/library/python:3.12-slim-bookworm

# Current CA certificates from Amazon Linux 2023 (rebuild now and then to pick up updates).
COPY --from=public.ecr.aws/amazonlinux/amazonlinux:2023 /etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem /etc/ssl/certs/ca-certificates.crt

COPY deps/ /opt/fraudops/lib/
COPY --chmod=755 aws /usr/local/bin/aws
COPY --chmod=755 cma-tool-runner /opt/fraudops/bin/cma-tool-runner
COPY skills/ /opt/skills/
COPY --chown=65534:65534 workspace/ /mnt/workspace/

ENV PYTHONPATH=/opt/fraudops/lib PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    CMA_TOOL_RUNNER_BIND=0.0.0.0:8080 HOME=/mnt/workspace
USER 65534:65534
WORKDIR /mnt/workspace
EXPOSE 8080
# The tool runner must start in AgentCore mode.
ENTRYPOINT ["/opt/fraudops/bin/cma-tool-runner", "agentcore"]
