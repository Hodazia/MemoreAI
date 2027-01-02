#!/usr/bin/env python3
"""Create or update the AgentCore Runtime for deployment/agentcore.

Usage:
    export AGENT_IMAGE_URI="<account>.dkr.ecr.<region>.amazonaws.com/telegram-agentcore:latest"
    export AGENTCORE_EXEC_ROLE_ARN="arn:aws:iam::<account>:role/<agentcore-exec-role>"
    export AWS_REGION="ap-south-1"
    # Plus container env vars (passed to AgentCore, never printed):
    #   BACKEND_BASE_URL, AGENT_INTERNAL_JWT_SECRET, OPENAI_API_KEY (and optional MODEL_*, TAVILY_*)
    python deployment/agentcore/deploy_runtime.py

Optional flags:
    --name NAME            Runtime name (or AGENTCORE_RUNTIME_NAME; default telegram_ai_agent)
    --network PUBLIC|VPC   Network mode (default PUBLIC; use PUBLIC with public HTTPS FastAPI + DB on FastAPI only)
    --idle-timeout SEC     Idle session timeout seconds (default 600)
    --max-lifetime SEC     Max session lifetime seconds (default 3600)
    --test                 After runtime is READY, run a free warmup + optional real ping test
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import boto3
from botocore.exceptions import ClientError

# Env vars forwarded into the AgentCore container (names only; values never printed).
CONTAINER_ENV_NAMES = [
    "BACKEND_BASE_URL",
    "AGENT_INTERNAL_JWT_SECRET",
    "AGENT_INTERNAL_JWT_ISSUER",
    "AGENT_INTERNAL_JWT_AUDIENCE",
    "OPENAI_API_KEY",
    "MODEL_NAME",
    "MODEL_TEMPERATURE",
    "MODEL_MAX_TOKENS",
    "MODEL_TIMEOUT",
    "TAVILY_API_KEY",
    "TAVILY_MAX_RESULTS",
    "TAVILY_RESEARCH_MODEL",
]


def _find_runtime_by_name(client, name: str) -> dict | None:
    token = None
    while True:
        kwargs = {"maxResults": 100}
        if token:
            kwargs["nextToken"] = token
        resp = client.list_agent_runtimes(**kwargs)
        for item in resp.get("agentRuntimes", []):
            if item.get("agentRuntimeName") == name:
                return item
        token = resp.get("nextToken")
        if not token:
            return None


def _wait_until_ready(client, runtime_id: str, timeout_seconds: int = 600) -> dict:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        info = client.get_agent_runtime(agentRuntimeId=runtime_id)
        status = info.get("status", "UNKNOWN")
        print(f"   status: {status}", flush=True)
        if status == "READY":
            return info
        if status in {"CREATE_FAILED", "UPDATE_FAILED", "DELETE_FAILED", "FAILED"}:
            raise SystemExit(
                f"Runtime entered failed status {status}: {info.get('failureReason') or info.get('statusReasons')}"
            )
        time.sleep(10)
    raise SystemExit("Timed out waiting for runtime to become READY.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default=os.environ.get("AGENTCORE_RUNTIME_NAME", "telegram_ai_agent"))
    parser.add_argument("--network", default=os.environ.get("AGENTCORE_NETWORK_MODE", "PUBLIC"))
    parser.add_argument("--idle-timeout", type=int, default=int(os.environ.get("AGENTCORE_IDLE_TIMEOUT", "600")))
    parser.add_argument("--max-lifetime", type=int, default=int(os.environ.get("AGENTCORE_MAX_LIFETIME", "3600")))
    parser.add_argument("--test", action="store_true", help="Run a free warmup invocation after READY")
    args = parser.parse_args()

    image_uri = os.environ.get("AGENT_IMAGE_URI", "").strip()
    role_arn = os.environ.get("AGENTCORE_EXEC_ROLE_ARN", "").strip()
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or "ap-south-1"
    if not image_uri or not role_arn:
        sys.exit("ERROR: export AGENT_IMAGE_URI and AGENTCORE_EXEC_ROLE_ARN first.")

    env_vars = {
        k: os.environ[k]
        for k in CONTAINER_ENV_NAMES
        if os.environ.get(k) not in (None, "")
    }
    missing_core = [
        k for k in ("BACKEND_BASE_URL", "AGENT_INTERNAL_JWT_SECRET", "OPENAI_API_KEY")
        if k not in env_vars
    ]
    if missing_core:
        print(f"WARNING: these recommended env vars are not set and will NOT be forwarded: {missing_core}")

    control = boto3.client("bedrock-agentcore-control", region_name=region)
    params = {
        "agentRuntimeArtifact": {"containerConfiguration": {"containerUri": image_uri}},
        "roleArn": role_arn,
        "networkConfiguration": {"networkMode": args.network},
        "protocolConfiguration": {"serverProtocol": "HTTP", "port": 8080, "path": "/invocations"},
        "lifecycleConfiguration": {
            "idleRuntimeSessionTimeout": args.idle_timeout,
            "maxLifetime": args.max_lifetime,
        },
        "environmentVariables": env_vars,
        "description": "Telegram AI agent on AgentCore (calls FastAPI internal agent APIs)",
    }

    existing = _find_runtime_by_name(control, args.name)
    try:
        if existing:
            print(f">> Updating existing AgentCore runtime '{args.name}' ({existing['agentRuntimeId']})...")
            resp = control.update_agent_runtime(agentRuntimeId=existing["agentRuntimeId"], **params)
        else:
            print(f">> Creating new AgentCore runtime '{args.name}'...")
            resp = control.create_agent_runtime(agentRuntimeName=args.name, **params)
    except ClientError as exc:
        err = exc.response.get("Error", {})
        raise SystemExit(f"AWS API error ({err.get('Code')}): {err.get('Message')}") from exc

    runtime_id = resp["agentRuntimeId"]
    runtime_arn = resp["agentRuntimeArn"]
    print(f"   agentRuntimeId: {runtime_id}")
    info = _wait_until_ready(control, runtime_id)

    # Ensure a DEFAULT endpoint exists (AgentCore normally creates DEFAULT automatically).
    qualifier = os.environ.get("AGENTCORE_QUALIFIER", "DEFAULT")
    try:
        endpoints = control.list_agent_runtime_endpoints(agentRuntimeId=runtime_id).get("runtimeEndpoints", [])
        names = [e.get("name") for e in endpoints]
        print(f"   endpoints: {names}")
        if qualifier not in names and not endpoints:
            ep = control.create_agent_runtime_endpoint(agentRuntimeId=runtime_id, name=qualifier)
            print(f"   created endpoint {ep.get('name') or qualifier}")
    except ClientError as exc:
        print(f"   (Could not list endpoints: {exc.response.get('Error', {}).get('Message')}; continuing)")

    print("\nRuntime ARN (non-secret — put this in FastAPI's AGENTCORE_RUNTIME_ARN):")
    print(f"export AGENTCORE_RUNTIME_ARN='{runtime_arn}'")
    print(f"export AWS_REGION='{region}'")

    if args.test:
        data = boto3.client("bedrock-agentcore", region_name=region)
        print("\n>> Sending free warmup invocation...")
        out = data.invoke_agent_runtime(
            agentRuntimeArn=runtime_arn,
            qualifier=qualifier,
            contentType="application/json",
            accept="application/json",
            payload=json.dumps({"action": "warmup"}).encode("utf-8"),
        )
        print("   warmup response:", out["response"].read().decode("utf-8"))


if __name__ == "__main__":
    main()
