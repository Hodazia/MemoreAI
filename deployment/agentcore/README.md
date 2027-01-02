# AgentCore Runtime Deployment (`deployment/agentcore`)

Self-contained agent runtime for **Amazon Bedrock AgentCore Runtime**, deployed separately from FastAPI.

- **FastAPI (EC2)** — deployed via `git clone <repo>` → place `.env` → `uv sync` → run `src/telegram_bot/main.py`.
  Owns Telegram webhook/polling (`/login`, `/connect`, uploads), **user JWT** auth, DB/business logic, RAG ingestion & retrieval, Pinecone/S3, OAuth token refresh (Fernet), and **HITL approval enforcement** (creates approval rows, sends Telegram cards, handles button callbacks, executes approved MCP calls with fresh OAuth tokens).
- **Agent (`deployment/agentcore/app.py`)** — runs in AgentCore Runtime (`0.0.0.0:8080`, `GET /ping`, `POST /invocations`), or locally via Python/uvicorn/Docker.
  Runs the LangChain agent loop (`create_agent` + `ChatOpenAI`), memory context, scope-filtered MCP tools (Gmail / Calendar / Notion via `fastmcp`), and Tavily web tools. Calls FastAPI's `/internal/agent/*` APIs over HTTP using an **internal agent JWT** (5-minute expiry, `HS256`, distinct from user JWT).

## Folder structure

```text
deployment/agentcore/
├── app.py                  # FastAPI entrypoint: GET /ping, POST /invocations (binds 0.0.0.0:8080)
├── agent_factory.py        # Agent builder/runner (port of agents/agent.py: prompt, memory, tools, create_agent)
├── backend_client.py       # Async HTTP client -> FastAPI /internal/agent/* with internal agent JWT
├── settings.py             # pydantic-settings (case-insensitive; env vars override local .env)
├── prompts.py              # SYSTEM_PROMPT (same prompt as src/telegram_bot/agents/prompts.py)
├── mcp_client.py           # MCP session + error capture + form elicitation (port of integrations/mcp/client.py)
├── mcp_config.py           # OAuth scope tables & tool_scopes_granted/gmail_write_capabilities helpers
├── approvals (in FastAPI)  # Approval card sending/callback/replay lives in src/telegram_bot/services/approval_service.py
├── requirements.txt        # Slim runtime deps (no SQLAlchemy/asyncpg/Pinecone/Chroma/PTB)
├── Dockerfile              # linux/arm64 image; CMD python deployment/agentcore/app.py
├── Dockerfile.dockerignore
├── build_and_push.sh       # Build linux/arm64 -> create ECR repo if needed -> push -> print IMAGE_URI
├── deploy_runtime.py       # boto3 create-or-update AgentCore runtime, wait for READY, optional warmup test
└── tools/
    ├── __init__.py         # build_base_tools (knowledge + memory + integrations status + web)
    ├── knowledge.py        # search_my_documents -> POST /internal/agent/knowledge/search
    ├── memory.py           # list_saved_memories / save_memory -> GET|POST /internal/agent/memories
    ├── gmail.py            # Gmail MCP tool builder + integration status context
    ├── calendar.py         # Calendar MCP tool builder + integration status context
    ├── notion.py           # Notion MCP tool builder + integration status context
    ├── mcp_common.py       # Shared MCP session/tool wrapper, scope filter, approval pause
    └── web.py              # Tavily search_web, extract_url, map_website, crawl_website, research_topic
```

## Two authentication modes (kept separate)

| Mode | Token | Used for | Verification |
|---|---|---|---|
| **User-facing API** | User JWT (`/api/v1/auth/login`, Telegram `/login` session) | Normal user endpoints (`/api/v1/...`, user identity, tenant ownership) | `get_current_user` + `JWT_SECRET_KEY` |
| **Agent → FastAPI internal API** | Internal agent JWT (`iss=telegram-api`, `aud=telegram-agent-api`, `exp` 5 min, `sub=user_id`, `conversation_id`, `scope` list) | `/internal/agent/*` endpoints called by AgentCore tools | `get_agent_identity` / `require_agent_scope(...)` + `AGENT_INTERNAL_JWT_SECRET` |

Scopes granted in `backend_client.py` (match `src/telegram_bot/services/agent_token_service.py`):
`agent:memory:read`, `agent:memory:write`, `agent:knowledge:search`, `agent:approval:create`, `agent:integration:read`, `agent:mcp:read`.

### Internal endpoints exposed by FastAPI

| Method & path | Scope | Purpose |
|---|---|---|
| `GET /internal/agent/health` | any valid agent JWT | Identity/auth check |
| `POST /internal/agent/knowledge/search` | `agent:knowledge:search` | RAG search (`search_user_knowledge` on FastAPI) |
| `GET /internal/agent/memories` | `agent:memory:read` | List user memories |
| `POST /internal/agent/memories` | `agent:memory:write` | Save a memory |
| `GET /internal/agent/integrations` | `agent:integration:read` | Connected status of Gmail/Calendar/Notion |
| `GET /internal/agent/mcp/config` | `agent:mcp:read` | Fresh OAuth headers + `mcpScopes` + `google_scopes` for user's MCP servers |
| `POST /internal/agent/approvals` | `agent:approval:create` | Persist pending approval in DB **and** send Telegram button card via FastAPI's bot |

> `GET /internal/agent/mcp/config` returns bearer access tokens for MCP servers — it is protected by `agent:mcp:read` and must be called over **HTTPS** in production.

## Environment variables

### AgentCore container env vars (passed via `create_agent_runtime` `environmentVariables` or local shell)

| Variable | Required | Notes |
|---|---|---|
| `BACKEND_BASE_URL` | Yes | URL of FastAPI **reachable from the agent**. Locally: `http://127.0.0.1:8000`. On AgentCore `PUBLIC`: `https://<public-fastapi-domain>` (never `localhost` on AgentCore). |
| `AGENT_INTERNAL_JWT_SECRET` | Yes | Must match FastAPI's `agent_internal_jwt_secret` exactly. |
| `AGENT_INTERNAL_JWT_ISSUER` | Optional | Default `telegram-api` (must match FastAPI). |
| `AGENT_INTERNAL_JWT_AUDIENCE` | Optional | Default `telegram-agent-api` (must match FastAPI). |
| `OPENAI_API_KEY` | Yes | LLM API key. |
| `MODEL_NAME` / `MODEL_TEMPERATURE` / `MODEL_MAX_TOKENS` / `MODEL_TIMEOUT` | Optional | Defaults `gpt-4o-mini` / `0.2` / `1000` / `30`. |
| `TAVILY_API_KEY` / `TAVILY_MAX_RESULTS` / `TAVILY_RESEARCH_MODEL` | Optional | Omit `TAVILY_API_KEY` to disable web tools cleanly. |
| `AGENTCORE_PORT` | Optional | Local HTTP port override (default `8080`). Do **not** change from `8080` inside AgentCore Runtime. |

**What the agent container does NOT need (stays only on FastAPI):**
`DATABASE_URL`, `OAUTH_ENCRYPTION_KEY`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `TELEGRAM_BOT_TOKEN`, `PINECONE_API_KEY`, S3 credentials, `JWT_SECRET_KEY`.

Locally, `settings.py` automatically reads `src/telegram_bot/.env` if present (real shell/container env vars always win, `case_sensitive=False`). Never copy `.env` into the Docker image.

### FastAPI env vars for split routing

| Variable | Meaning |
|---|---|
| `AGENT_INTERNAL_JWT_SECRET` | Same shared secret as AgentCore (already supported in `config.py`). |
| `AGENTCORE_RUNTIME_ARN` | Non-empty → FastAPI chat handlers call AWS AgentCore (`InvokeAgentRuntime`, SigV4). |
| `AGENTCORE_LOCAL_URL` | Non-empty → FastAPI chat handlers call a locally running `app.py` over HTTP (e.g. `http://127.0.0.1:18080`). Overrides ARN when both are set. Useful for testing the full split locally. |
| `AGENTCORE_REGION` | Optional region override (defaults to `AWS_REGION`). |
| `AGENTCORE_INVOKE_TIMEOUT` | Read timeout seconds (default `240`). |
| *(both empty)* | FastAPI runs `src/telegram_bot/agents/agent.py` `ask_agent` in-process (rollback switch — zero config). |

Both `tg/handlers.py` (`message_handler`) and `services/chat_service.py` (`process_user_message`) use this routing. FastAPI still loads chat history, saves the user message before the call and the assistant reply after it, and delivers replies over Telegram (`send_long_text`).

---

## 1. Run & invoke locally (no Docker)

Requires the repo `.venv` (or `uv sync`) and FastAPI running so `/internal/agent/*` is reachable.

### 1A. Start FastAPI (if not already running)

FastAPI reads `src/telegram_bot/.env` (via `core/config.py`) plus real environment variables:

```bash
# From repo root — runs from src/telegram_bot/main.py via installed package
uv run uvicorn telegram_bot.main:app --host 0.0.0.0 --port 8000 --workers 1
# Equivalent direct module form from src/:
# PYTHONPATH=src uv run uvicorn telegram_bot.main:app --host 0.0.0.0 --port 8000 --workers 1
```

On EC2 production with webhook (set `WEBHOOK_BASE_URL=https://api.yourdomain.com` and `TELEGRAM_WEBHOOK_SECRET` in `src/telegram_bot/.env` — FastAPI lifespan calls `set_webhook` automatically; never run a second local poller for the same bot token).

### 1B. Invoke the agent directly in Python (smoke test)

Use a synthetic test `user_id` (e.g. `900001`) for safe checks — it has no OAuth connections and won't send Telegram messages:

```bash
BACKEND_BASE_URL=http://127.0.0.1:8000 .venv/bin/python - <<'PY'
import asyncio
from deployment.agentcore.agent_factory import run_agent

async def main():
    reply = await run_agent(
        messages=[("user", "Reply with exactly: AGENT_LOCAL_OK")],
        user_id=900001,
        conversation_id=None,
        chat_id=None,
    )
    print("Reply:", reply)

asyncio.run(main())
PY
```

### 1C. Run the AgentCore HTTP server locally and invoke `/invocations`

Run on port `18080` locally so you never collide with FastAPI on `8000` or anything on `8001`:

```bash
BACKEND_BASE_URL=http://127.0.0.1:8000 AGENTCORE_PORT=18080 python deployment/agentcore/app.py
# Alternative (module mode):
# BACKEND_BASE_URL=http://127.0.0.1:8000 uvicorn deployment.agentcore.app:app --host 0.0.0.0 --port 18080
```

In another terminal:

```bash
# Health (AgentCore contract)
curl -s http://127.0.0.1:18080/ping
# {"status":"Healthy"}

# Free warmup (starts server path without spending LLM tokens)
curl -s -X POST http://127.0.0.1:18080/invocations \
  -H 'Content-Type: application/json' \
  -d '{"action":"warmup"}'
# {"response":"warm"}

# Real agent turn (prompt shorthand also accepted by app.py)
curl -s -X POST http://127.0.0.1:18080/invocations \
  -H 'Content-Type: application/json' \
  -d '{"prompt":"Reply with exactly: LOCAL_INVOCATION_OK","user_id":900001}'

# Or messages list matching FastAPI's payload
curl -s -X POST http://127.0.0.1:18080/invocations \
  -H 'Content-Type: application/json' \
  -d '{"messages":[["user","What do you remember about me?"]],"user_id":900001,"chat_id":null}'
```

### 1D. Test the full local split through FastAPI → local AgentCore wrapper

With FastAPI running on `8000` and local AgentCore HTTP server on `18080`, start FastAPI with:

```bash
AGENTCORE_LOCAL_URL=http://127.0.0.1:18080 BACKEND_BASE_URL=http://127.0.0.1:8000 \
  uv run uvicorn telegram_bot.main:app --host 0.0.0.0 --port 8000 --workers 1
```

Now any logged-in Telegram user message handled by FastAPI calls `http://127.0.0.1:18080/invocations` (with per-user lock and deterministic session), the agent calls back into FastAPI `/internal/agent/*`, HITL approval cards are sent by FastAPI's bot, and button callbacks execute on FastAPI. Remove `AGENTCORE_LOCAL_URL` and restart FastAPI to fall back to in-process `ask_agent`.

## 2. Local Docker build & test (same image as AWS)

From **repo root**:

```bash
docker build --platform linux/arm64 \
  -f deployment/agentcore/Dockerfile \
  -t telegram-agentcore:local .

# Run locally on host port 18080 (container listens on 8080); pass env explicitly, never bake .env
docker run --rm --platform linux/arm64 -p 18080:8080 \
  -e BACKEND_BASE_URL="http://host.docker.internal:8000" \
  -e AGENT_INTERNAL_JWT_SECRET="$AGENT_INTERNAL_JWT_SECRET" \
  -e OPENAI_API_KEY="$OPENAI_API_KEY" \
  -e TAVILY_API_KEY="$TAVILY_API_KEY" \
  telegram-agentcore:local

curl -s http://127.0.0.1:18080/ping
```

(Note: `host.docker.internal:8000` lets the Linux container reach FastAPI running on your Mac host.)

## 3. Build, push to ECR, and deploy to AWS AgentCore Runtime

### 3.1 Prerequisites & IAM roles

1. **ECR push permissions on your deployer** (`ecr:CreateRepository`, `DescribeRepositories`, `GetAuthorizationToken`, `BatchCheckLayerAvailability`, `InitiateLayerUpload`, `UploadLayerPart`, `CompleteLayerUpload`, `PutImage`) and **STS** `GetCallerIdentity`.
2. **AgentCore Execution Role** (assumed by `bedrock-agentcore.amazonaws.com` via `sts:AssumeRole`, with `StringEquals` `aws:SourceAccount` and `ArnLike` `aws:SourceArn` scoped to your runtime ARN pattern — see `deploy.md` Section 6.3 for exact JSON). Needs:
   - ECR pull: `ecr:BatchGetImage`, `ecr:GetDownloadUrlForLayer`, `ecr:BatchCheckLayerAvailability` on the agent ECR repo, plus `ecr:GetAuthorizationToken` on `*` (ECR auth token resource must be `*`).
   - CloudWatch Logs write (`logs:CreateLogGroup`, `CreateLogStream`, `PutLogEvents`, `DescribeLogStreams`) and optional X-Ray (`xray:PutTraceSegments`, `PutTelemetryRecords`) and Bedrock model invocation only if using Bedrock models (this agent uses OpenAI via `OPENAI_API_KEY`).
3. **FastAPI EC2 instance IAM role** — needs permission to invoke the runtime (`InvokeAgentRuntime` on the runtime ARN **and** its endpoints: `arn:aws:bedrock-agentcore:<region>:<account>:runtime/<id>` and `arn:aws:bedrock-agentcore:<region>:<account>:runtime/<id>/runtime-endpoint/*`):

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [
       {
         "Sid": "InvokeAgentCoreRuntime",
         "Effect": "Allow",
         "Action": ["bedrock-agentcore:InvokeAgentRuntime"],
         "Resource": [
           "arn:aws:bedrock-agentcore:REGION:ACCOUNT_ID:runtime/RUNTIME_ID",
           "arn:aws:bedrock-agentcore:REGION:ACCOUNT_ID:runtime/RUNTIME_ID/runtime-endpoint/*"
         ]
       }
     ]
   }
   ```

   Do **not** configure `customJWTAuthorizer` on the runtime when calling via `boto3` SigV4 — leave default AWS_IAM inbound auth.

### 3.2 Build & push `linux/arm64` image

```bash
export AWS_REGION=ap-south-1
# optional: ECR_REPO=telegram-agentcore IMAGE_TAG=v1
./deployment/agentcore/build_and_push.sh
# At the end it prints:
# export AGENT_IMAGE_URI='<account>.dkr.ecr.<region>.amazonaws.com/telegram-agentcore:latest'
export AGENT_IMAGE_URI='<pasted image uri>'
```

### 3.3 Create (or update) the AgentCore Runtime

`deploy_runtime.py` looks up an existing runtime by `AGENTCORE_RUNTIME_NAME` (default `telegram_ai_agent`), calls `update_agent_runtime` if found or `create_agent_runtime` otherwise, waits for `READY`, and prints the runtime ARN. Only the whitelisted env vars listed in `CONTAINER_ENV_NAMES` are forwarded — secrets are never printed.

```bash
export AWS_REGION=ap-south-1
export AGENTCORE_EXEC_ROLE_ARN="arn:aws:iam::<account>:role/<agentcore-exec-role>"
export AGENT_IMAGE_URI="<from previous step>"

# Container env values (export them; never paste into scripts committed to git)
export BACKEND_BASE_URL="https://api.yourdomain.com"   # public HTTPS FastAPI URL reachable from AgentCore
export AGENT_INTERNAL_JWT_SECRET="<same value as FastAPI>"
export AGENT_INTERNAL_JWT_ISSUER="telegram-api"
export AGENT_INTERNAL_JWT_AUDIENCE="telegram-agent-api"
export OPENAI_API_KEY="<openai key>"
export TAVILY_API_KEY="<tavily key>"                     # optional

python deployment/agentcore/deploy_runtime.py --test
# Or if boto3 isn't in your global python, use repo venv:
# .venv/bin/python deployment/agentcore/deploy_runtime.py --test
```

Save the printed `AGENTCORE_RUNTIME_ARN` and put it into FastAPI's `src/telegram_bot/.env` on EC2 (plus `AGENTCORE_LOCAL_URL` left empty), then restart FastAPI.

> **Network note (`PUBLIC`):** AgentCore in `PUBLIC` mode must reach `BACKEND_BASE_URL` over public HTTPS. Your FastAPI (EC2 + Caddy/ALB HTTPS) is public — PostgreSQL stays on EC2's localhost/private network and is **never** accessed by AgentCore. Only `/internal/agent/*` crosses the internet (HTTPS + internal JWT).

### 3.4 Test the deployed runtime directly with AWS CLI

```bash
RUNTIME_ARN="<your runtime arn>"
SESSION_ID="$(python3 -c 'import secrets; print(secrets.token_hex(32))')"

# Free warmup
aws bedrock-agentcore invoke-agent-runtime \
  --region ap-south-1 \
  --agent-runtime-arn "$RUNTIME_ARN" \
  --qualifier DEFAULT \
  --runtime-session-id "$SESSION_ID" \
  --content-type application/json \
  --accept application/json \
  --cli-read-timeout 300 \
  --cli-binary-format raw-in-base64-out \
  --payload '{"action":"warmup"}' \
  /tmp/agentcore_warmup.json && cat /tmp/agentcore_warmup.json

# Real turn
aws bedrock-agentcore invoke-agent-runtime \
  --region ap-south-1 \
  --agent-runtime-arn "$RUNTIME_ARN" \
  --qualifier DEFAULT \
  --runtime-session-id "$SESSION_ID" \
  --content-type application/json \
  --accept application/json \
  --cli-read-timeout 300 \
  --cli-binary-format raw-in-base64-out \
  --payload '{"messages":[["user","Reply with exactly: AGENTCORE_OK"]],"user_id":900001,"chat_id":null}' \
  /tmp/agentcore_out.json && cat /tmp/agentcore_out.json
```

(`--runtime-session-id` must be 33–256 chars matching `[a-zA-Z0-9][a-zA-Z0-9-_]*` — `secrets.token_hex(32)` is 64 hex chars and always valid. `--cli-read-timeout 300` overrides AWS CLI's default 60s socket timeout.)

### 3.5 Updating code later

```bash
export IMAGE_TAG=$(date +%Y%m%d-%H%M)
./deployment/agentcore/build_and_push.sh
export AGENT_IMAGE_URI="$(aws sts get-caller-identity --query Account --output text).dkr.ecr.${AWS_REGION}.amazonaws.com/${ECR_REPO:-telegram-agentcore}:${IMAGE_TAG}"
python deployment/agentcore/deploy_runtime.py --test
```

## How HITL approvals work in the split

1. Agent on AgentCore calls a sensitive MCP tool (`send_message`, `create_event`, etc.).
2. Google MCP returns `InputRequiredResult` (`status == "input_required"` from `call_mcp_tool`, which uses `allow_input_required=True` and the real `requestState`).
3. Agent calls `POST /internal/agent/approvals` (internal JWT) with `chat_id`, tool, immutable `arguments`, and elicitation fields (`request_state`, `request_key`, `decision_field`, `message`, `question_title`, `options`).
4. **FastAPI** runs `create_and_send_telegram_approval` → inserts `Approval` row (10-min expiry) and sends the inline-button Telegram card (`mcpappr:<approval_id>:<idx>`) using its own bot token.
5. Agent immediately returns `APPROVAL_PENDING` to the model (never claims the email was sent).
6. When the user taps Allow/Deny, Telegram webhook hits **FastAPI**, where `handle_approval_callback` verifies Telegram login/ownership, expiry, and atomic single-use status; denies locally without calling MCP, or refreshes OAuth token from DB, checks `tool_scopes_granted`, and replays `call_mcp_tool` with `request_state` + `input_responses`. It edits the Telegram card and appends a conversation note to `messages` so the next AgentCore turn sees the outcome.

## Observability & cost notes

- AgentCore logs go to CloudWatch Logs (`/aws/bedrock-agentcore/runtimes/...` — view with `aws logs tail <log-group> --follow`). DB-backed `AgentTrace`/`LLMEvent` rows from `ObservabilityCollector` are not written from inside AgentCore (the agent container intentionally has no DB credentials); FastAPI still stores full conversation `messages` and approval outcomes. Token usage is available in container logs/CloudWatch and OpenAI dashboard.
- `GET /ping` returns `{"status": "Healthy"}` (not `HealthyBusy`) so idle sessions are reclaimed after `idleRuntimeSessionTimeout` (default 600s in `deploy_runtime.py`). Use the `{"action": "warmup"}` payload for free pre-demo warmups (no OpenAI tokens spent).
