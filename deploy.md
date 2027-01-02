# Deploying to AWS — Live Demo Guide (AgentCore Runtime + ECS / EC2)

This guide explains how to deploy this project (`Telegram AI Agent` — FastAPI + `python-telegram-bot` + LangChain `create_agent` + Google/Notion MCP + human-in-the-loop approvals + Pinecone RAG + S3 document storage) to AWS for a **live demo**.

It covers:

1. **Requested architecture:** AI agent on **Amazon Bedrock AgentCore Runtime**, FastAPI on **Amazon ECS (Fargate)** or **Amazon EC2**.
2. **Cheaper / simpler alternatives** for a live demo (running FastAPI and the agent together in one process on a single EC2 instance or one ECS Fargate task — **zero agent code changes**).
3. **Honest opinion** on whether splitting onto AgentCore helps or hurts a live demo.
4. **Full step-by-step instructions**, architecture diagrams, ready-to-paste IAM policies, Dockerfiles, entrypoint, and FastAPI-to-AgentCore client code.
5. **Cost optimization and exact cost traps** (NAT Gateway, ALB + public IPv4 fees, RDS in a private VPC + AgentCore VPC egress, idle microVM sessions, Tavily Research, Secrets Manager, CloudWatch Logs).
6. **AgentCore deployment and IAM permissions** (execution role trust + policy, FastAPI caller role, ECS task role vs task execution role, S3/ECR/secrets access).
7. **Live-demo checklist, rollback, and teardown** so you do not keep paying after the demo.

> **Scope note:** This file is documentation only. Code snippets marked **"create this file"** or **"edit this file"** are changes *you* apply when you choose the split architecture (Option C). Nothing in the repository's Python code is changed by this document, and nothing here commits to git. Never commit `.env` files or paste real secret values into tickets, chat, or screenshots.

---

## Table of contents

- [1. Executive summary: which option should you pick?](#1-executive-summary-which-option-should-you-pick)
- [2. Codebase facts that directly affect deployment](#2-codebase-facts-that-directly-affect-deployment)
- [3. Target split architecture (AgentCore Runtime + FastAPI on EC2/ECS)](#3-target-split-architecture-agentcore-runtime--fastapi-on-ec2ecs)
- [4. Code changes required for the AgentCore split (Option C only)](#4-code-changes-required-for-the-agentcore-split-option-c-only)
- [5. Shared AWS & external prerequisites](#5-shared-aws--external-prerequisites)
- [6. IAM permissions, roles, and trust policies](#6-iam-permissions-roles-and-trust-policies)
- [7. Deploying the agent on Amazon Bedrock AgentCore Runtime](#7-deploying-the-agent-on-amazon-bedrock-agentcore-runtime)
- [8. FastAPI on EC2 (Options A1 and C1)](#8-fastapi-on-ec2-options-a1-and-c1)
- [9. FastAPI on ECS Fargate (Options B and C2)](#9-fastapi-on-ecs-fargate-options-b-and-c2)
- [10. Cheapest path in detail: single EC2 running everything in-process (Option A1)](#10-cheapest-path-in-detail-single-ec2-running-everything-in-process-option-a1)
- [11. External services configuration for production (Telegram, Google OAuth, Notion, OpenAI, Pinecone)](#11-external-services-configuration-for-production-telegram-google-oauth-notion-openai-pinecone)
- [12. Cost optimization and traps to avoid](#12-cost-optimization-and-traps-to-avoid)
- [13. Live-demo runbook, observability, rollback, and teardown](#13-live-demo-runbook-observability-rollback-and-teardown)

---

## 1. Executive summary: which option should you pick?

### My honest opinion

For a **short live demo** (a few minutes on stage or over Zoom), **Option A1 — one EC2 instance running FastAPI and `ask_agent` in the same Python process** is cheaper, simpler, has no AgentCore cold starts, needs **zero code changes**, and is the easiest to debug live.

Splitting the agent onto **Bedrock AgentCore Runtime** is worth doing when **one of these is true**:

- Your demo or review specifically requires showing the agent hosted on **Bedrock AgentCore Runtime** (for example, an architecture requirement, customer ask, or compliance/isolation story).
- You want per-session **microVM isolation**, serverless agent scaling independent of the web tier, and consumption-based compute where CPU scales to zero during LLM/tool I/O waits.
- You plan to scale beyond a single always-on process and want the agent tier managed by AWS.

It is **not** free magic for this codebase out of the box:

- `ask_agent()` is currently called **in-process** from `src/telegram_bot/tg/handlers.py` and `src/telegram_bot/services/chat_service.py`. Moving it to AgentCore requires a small HTTP server wrapper on port `8080` and a remote invoke client on FastAPI (all code is provided in [Section 4](#4-code-changes-required-for-the-agentcore-split-option-c-only)).
- Human-in-the-loop (HITL) approvals only work cleanly across the split if **both** sides share **PostgreSQL** and **`OAUTH_ENCRYPTION_KEY`**, and AgentCore gets **`chat_id` + a `telegram.Bot` client** so it can send the Telegram approval card.
- In AgentCore `PUBLIC` network mode (recommended to avoid NAT Gateway costs), the agent container runs in **AWS-managed network**, **not inside your VPC**. It therefore **cannot connect to a database on `localhost` or a private-only RDS instance**. Use an internet-reachable Postgres with SSL such as **Neon free tier / Supabase free tier** (or run AgentCore in `VPC` mode and pay for NAT Gateway internet egress — see cost traps).
- First invocation after a session expires is a **cold start** (microVM start + Python imports + image layer warm-up). You mitigate this by warming up sessions right before the demo (Section 7.6 and Section 13).

### Option comparison at a glance

| Option | Agent runs | FastAPI runs | Code changes needed | DB networking requirement | Estimated fixed monthly infra cost (us-east-1 list prices, 24/7, excl. tokens/APIs) | Cold-start risk during demo | When to pick |
|---|---|---|---|---|---|---|---|
| **A1. Single EC2 (Recommended cheapest & safest demo)** | In-process inside FastAPI (`ask_agent` direct) | EC2 `t4g.small` (2 GB ARM) or `t4g.micro` (1 GB + swap), Docker + Caddy HTTPS + Elastic IP | **None** | Local Docker Postgres in compose *or* Neon free tier | **~$15–18/mo** (`t4g.micro` ~$11–13, `t4g.small` ~$17–19) incl. IPv4 + EBS; potentially **$0 cash** if covered by Free Tier credits. Neon/Pinecone Starter = $0 | **None** once booted | You want the most reliable, cheapest live demo and AgentCore is optional |
| **A2. ECS Fargate in-process** | In-process inside FastAPI | 1 Fargate task (`0.5 vCPU / 1 GB` ARM) | **None** | Neon/Supabase free Postgres (public SSL) | **~$18/mo** with public IP + no ALB/NAT (Caddy sidecar), **~$42/mo** with ALB + ACM | Low (task already running) | You want container service management without AgentCore |
| **B / C2 terminology note** | Throughout this doc **Option B = Fargate in-process**, **Option C1 = AgentCore + EC2**, **Option C2 = AgentCore + Fargate** | — | — | — | — | — | — |
| **C1. AgentCore + FastAPI on EC2 (Your split on EC2)** | **AgentCore Runtime** microVMs (ARM64, HTTP `:8080`) | EC2 `t4g.small` + Caddy HTTPS + Elastic IP (or Docker) | Entrypoint + minimal reqs + Dockerfile + FastAPI remote client + small handler/bot edits (Section 4) | **Must be reachable from AgentCore**: Neon/Supabase public SSL Postgres (or VPC mode + NAT) | **~$18–21/mo** EC2/IPv4/EBS + **~$0–3/mo** AgentCore compute for demo traffic + ECR/logs pennies. DB/Pinecone $0 on free tiers | **Yes on cold session** (mitigate with pre-demo warmup + 10 min idle timeout on demo day) | You must show AgentCore Runtime and want to minimize AWS bill |
| **C2. AgentCore + FastAPI on ECS Fargate (Your full serverless split)** | **AgentCore Runtime** microVMs | ECS Fargate service (`desiredCount=1`, `0.5 vCPU / 1 GB` or `1 vCPU / 2 GB` ARM) | Same Section 4 changes | Same: public SSL Postgres for `PUBLIC` mode (or VPC mode + NAT) | **~$18/mo** Fargate + public IPv4 (no ALB, no NAT; Caddy sidecar, manual DNS if IP changes) up to **~$42/mo** with ALB/ACM, plus **~$0–3/mo** AgentCore compute for demo traffic | **Yes on cold session** (warm up before demo) | You want serverless containers **and** AgentCore Runtime |

> **About model/API costs:** None of the table rows include OpenAI tokens, Tavily searches/research, or Pinecone usage beyond the free tier. With `gpt-4o-mini` (`$0.15/M` input, `$0.60/M` output tokens — the defaults in `core/config.py`) typical Q&A/RAG messages cost fractions of a cent to a couple of cents each. **Tavily deep research (`research_topic`) can cost far more per call** — see Section 12.3.

### Recommendation summary

- **Live demo in the next few days, no hard AgentCore requirement?** Use **Option A1** (Section 8 + Section 10) on `t4g.small` with Neon free Postgres and Pinecone free Starter index.
- **Must demonstrate AgentCore Runtime, minimal budget?** Use **Option C1**: AgentCore Runtime (`networkMode="PUBLIC"`) + Neon free Postgres + FastAPI on a single `t4g.small` EC2 behind Caddy (Section 8). Skip ALB, skip NAT Gateway, skip RDS, skip ElastiCache.
- **Must demonstrate AgentCore Runtime + ECS Fargate ("full serverless")?** Use **Option C2** (Sections 7 and 9). If budget matters, run Fargate in public subnets with `assignPublicIp=ENABLED` and **no NAT Gateway** and **no ALB** (Caddy sidecar with a DNS A record — see Section 9.3). If you use an ALB for stable DNS + ACM, budget ~$25/mo extra for the load balancer and its IPv4 addresses.

---

## 2. Codebase facts that directly affect deployment

These were verified directly against the source files in this repository. Read them before choosing container counts, env vars, or network modes.

### 2.1 Environment loading and settings

- `src/telegram_bot/core/config.py` resolves its dotenv file relative to the package:
  `_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"` → **`src/telegram_bot/.env`**, **not** the repo-root `.env`.
- `pydantic-settings` gives real OS environment variables priority over `.env` values. On AWS, **inject environment variables via Docker `--env-file` (on the host, outside the image), ECS task definition `environment` / `secrets`, or AgentCore `environmentVariables`**. Do not bake `src/telegram_bot/.env` or repo `.env` into Docker images.
- `.gitignore` ignores `.env`, but **Docker does not read `.gitignore`** — you must add a **`.dockerignore`** that excludes `.env`, `src/telegram_bot/.env`, `.venv`, `.git`, and `uploads/` (provided in Section 4.3).
- Defaults that **must be overridden in production/demo**:
  - `JWT_SECRET_KEY` defaults to `"change-me-in-production"` → set a random 64-char hex secret.
  - `ADMIN_PASSWORD` defaults to `"admin"` (`ADMIN_USERNAME="admin"`) → set a strong password; `main.py` calls `create_admin_if_not_exists()` on startup.
  - `OAUTH_ENCRYPTION_KEY` defaults to `""` → OAuth encryption raises `RuntimeError` at first use (`core/security.py`). Generate a Fernet key (Section 5.5).
  - `APP_ENV` defaults to `"development"` → set `APP_ENV=production` (or `staging` for a demo).

### 2.2 FastAPI lifespan, webhook auto-registration, and polling (`main.py`)

`src/telegram_bot/main.py` creates a module-level PTB `Application` via `create_telegram_application()` and manages it in FastAPI `lifespan`:

1. Calls `await create_tables()` (`Base.metadata.create_all`). It creates **missing tables only**; there is **no Alembic migration runner** here, so `create_all` will not alter existing columns. For a fresh demo database this is fine.
2. Initializes PTB `telegram_application`.
3. If **`WEBHOOK_BASE_URL` is non-empty**:
   - `tg/bot.py` builds the PTB app with `.updater(None)` (no polling updater).
   - Startup calls `set_webhook(url=WEBHOOK_BASE_URL + WEBHOOK_PATH, allowed_updates=["message", "callback_query"], secret_token=TELEGRAM_WEBHOOK_SECRET or None, drop_pending_updates=False)`.
   - Default `WEBHOOK_PATH` is `/telegram/webhook`.
4. If **`WEBHOOK_BASE_URL` is empty**:
   - Startup calls `delete_webhook(drop_pending_updates=False)` and starts **long polling** (`getUpdates`).
5. On shutdown, `main.py` **intentionally does not call `delete_webhook`** so `--reload`/restarts do not cause webhook flapping. Consequence: after you terminate production, Telegram will keep trying your old URL until you run `deleteWebhook` on that bot (do this only on your demo bot, never on a bot you still run locally — see Section 13.5).

**Critical warning — do not reuse your local dev bot token on AWS while local dev is running.**
You currently have local processes using a live bot (`uvicorn` on port `8000` + ngrok webhook). If you deploy FastAPI on AWS with the **same `TELEGRAM_BOT_TOKEN`**:

- The AWS instance will overwrite Telegram's webhook to your AWS domain on startup.
- If your local `uvicorn` reloads/restarts while `WEBHOOK_BASE_URL` points to ngrok, it will steal the webhook back.
- If one side has empty `WEBHOOK_BASE_URL`, it switches to `getUpdates` polling and disconnects the webhook entirely (`Conflict: terminated by other getUpdates request`).

**Best practice for the demo:** create a **second bot with `@BotFather`** (for example `@YourDemoStagingBot`) and deploy it to AWS with its own `TELEGRAM_BOT_TOKEN`. Keep your local dev bot running untouched on its own token. Telegram bots are free and unlimited to create.

**Concurrency and worker count facts:**

- `main.py`'s webhook route (`POST {settings.webhook_path}`) checks `X-Telegram-Bot-Api-Secret-Token` using `secrets.compare_digest`, calls `await telegram_application.update_queue.put(update)`, and **returns `{"status": "ok"}` immediately**.
  - **Good news:** Telegram's HTTP webhook request does **not** wait for `ask_agent`, OpenAI, or AgentCore. Slow agent calls and even 90-second Tavily research calls **do not cause Telegram webhook timeouts** or load-balancer idle timeouts on `/telegram/webhook`.
- **PTB processes updates sequentially by default.** `python-telegram-bot` v22 defaults `max_concurrent_updates=1`, and `src/telegram_bot/tg/bot.py` does not override it. So while one message is in `ask_agent` for 25 seconds, **all other users' messages and HITL approval button taps (`CallbackQueryHandler`) sit in `update_queue` waiting**.
  - Fix for demos: set `.concurrent_updates(16)` in `tg/bot.py` (Section 4.6). Because Telegram `callback_query` taps must be answered quickly, this is a big UX improvement on stage.
- **Run exactly 1 uvicorn worker per container/process (`--workers 1`), and `desiredCount=1` on ECS for a demo.**
  - `lifespan` starts one PTB `Application` per process. Multiple uvicorn workers would each run `lifespan`, each start a PTB application and `set_webhook`, and each keep separate in-memory `ConversationHandler` state (`/login` and `/register` multi-step flows!). A user typing `/login` then their username could hit worker B after starting on worker A and lose state.
  - Same reason to run `desiredCount=1` on ECS Fargate: multiple Fargate tasks behind an ALB without sticky sessions will break `/login` `ConversationHandler` state across turns. Keep `desiredCount=1` for the demo.

### 2.3 Database URL, driver, and SSL (`core/database.py`)

- The async engine uses `asyncpg`, so `DATABASE_URL` must use the **`postgresql+asyncpg://`** scheme:
  - Correct: `postgresql+asyncpg://USER:PASSWORD@HOST:5432/DBNAME`
  - Wrong: `postgres://...` or `postgresql://...` (SQLAlchemy treats plain `postgresql://` as sync `psycopg2` and fails — note Neon/Supabase dashboards hand you `postgresql://...` or `postgres://...` by default, so rewrite the scheme).
- SSL handling in `core/database.py`:
  - It removes `sslmode` and `ssl` query params from the URL before creating the engine (asyncpg rejects `?sslmode=...` directly).
  - SSL is forced (`connect_args={"ssl": "require"}`) when:
    - `DATABASE_SSL=true`, or
    - `sslmode` query param is not `disable`/`allow`, or
    - neither of the above and the host is not in `{"", "localhost", "127.0.0.1", "::1"}`.
  - `DATABASE_SSL=false` forces SSL off.
  - **Practical result:** with Neon/Supabase, a plain `postgresql+asyncpg://USER:PASS@ep-xxx.region.aws.neon.tech/dbname` URL automatically gets `ssl=require` (host is not local). Set `DATABASE_SSL=true` explicitly on both FastAPI and AgentCore for clarity.
- **Connection pooling at scale on AgentCore:** each AgentCore runtime session microVM has its own Python process and its own SQLAlchemy `asyncpg` pool (SQLAlchemy defaults `pool_size=5`, `max_overflow=10` — up to ~15 connections per microVM if heavily concurrent). For a demo this is small (1–10 microVMs), but:
  - Prefer **Neon's default endpoint** (goes through Neon's built-in connection proxy and works cleanly with asyncpg prepared statements).
  - Be careful with **PgBouncer in `transaction` mode** (e.g., Supabase pooler port `6543`): asyncpg's prepared-statement cache can collide across pooled connections (`DuplicatePreparedStatementError`). Prefer Neon's default endpoint for this demo; if you ever use transaction-mode PgBouncer, add `"statement_cache_size": 0` to `connect_args` in `core/database.py`.
  - Avoid AWS RDS for a demo unless you specifically want RDS: RDS costs money 24/7, and if it is private-only then AgentCore `PUBLIC` mode cannot reach it (forcing VPC mode + NAT Gateway costs).

### 2.4 OAuth tokens, Fernet encryption, and MCP credentials

- OAuth access/refresh tokens are stored **in PostgreSQL** (`oauth_connections` table) encrypted with **Fernet** using `OAUTH_ENCRYPTION_KEY` (`core/security.py` `encrypt_secret`/`decrypt_secret`).
- Both **FastAPI** (OAuth callback exchanges code for tokens, saves them encrypted; Phase 2 approval callback replays MCP tools) and **AgentCore** (loads user's MCP connections in `get_connection`, refreshes expired Google tokens, calls MCP tools in `ask_agent`) access these rows.
- Therefore in the split architecture (Option C):
  - `OAUTH_ENCRYPTION_KEY` must be **byte-for-byte identical** on FastAPI and AgentCore. Different keys → `cryptography.fernet.InvalidToken` when decrypting tokens, even if `DATABASE_URL` is shared. Never regenerate it after connecting accounts without re-encrypting stored tokens.
  - `DATABASE_URL` must point to the **same database**.
  - **`GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` must be set on both**: AgentCore's `integrations/mcp/connections.py` calls `refresh_google_token` using `settings.google_client_id` / `settings.google_client_secret` when a Google access token expires mid-conversation.
  - **Notion** uses PKCE + dynamic OAuth client registration discovered from `https://mcp.notion.com/.well-known/oauth-protected-resource` — there are no `NOTION_CLIENT_ID` env vars in `Settings`. Set `BACKEND_BASE_URL` consistently anyway because `notion_redirect_uri()` builds from `BACKEND_BASE_URL + "/integrations/oauth/notion/callback"`.

### 2.5 Models, embeddings, vector search, web tools, and Redis

- **LLM is OpenAI, not Bedrock:** `agents/agent.py` uses `ChatOpenAI(model=settings.model_name, ...)` (`MODEL_NAME` default `gpt-4o-mini`, `MODEL_TIMEOUT=30` seconds per LLM call, `MODEL_MAX_TOKENS=1000`).
  - Consequence: **AgentCore execution role does NOT need `bedrock:InvokeModel`** for the app to work. Only add Bedrock model permissions if you rewrite `agent.py` to use `ChatBedrock`/`ChatBedrockConverse` (optional snippet included in Section 6.3).
  - Outbound **internet HTTPS (`443`) access from AgentCore is mandatory** for: `api.openai.com`, `api.telegram.org`, Pinecone index host (`*.pinecone.io`), Tavily (`api.tavily.com`), Google MCP (`gmailmcp.googleapis.com`, `calendarmcp.googleapis.com`), Notion MCP (`mcp.notion.com`), and OAuth token refresh endpoints (`oauth2.googleapis.com`, Notion OAuth discovery/token endpoints).
- **Embeddings & Pinecone:** `integrations/pinecone/client.py` uses `OpenAIEmbeddings(model=settings.embedding_model)` (`EMBEDDING_MODEL` default `text-embedding-3-small` → **1536 dimensions**) and `PineconeVectorStore` (`PINECONE_API_KEY`, `PINECONE_INDEX_NAME` default `telegram-ai-agent`).
  - Create your Pinecone index with **dimension = 1536** and **metric = cosine**, serverless (free Starter tier is enough for a demo). A dimension mismatch is a classic demo-day failure.
  - User knowledge namespaces are `user-{user_id}` (`services/knowledge_service.py`), so one shared index isolates users by namespace.
- **Tavily:** `agents/tools.py` imports `from tavily import TavilyClient` (package **`tavily-python`**), not `langchain_tavily`. `TAVILY_API_KEY` is optional at startup (`None` allowed) but web tools fail at call time with "Web research is not configured" if unset.
- **Redis is not used:** `REDIS_URL` exists in `config.py` (default `redis://localhost:6379/0`), but **no module under `src/telegram_bot` imports `redis`**. Do **not** provision ElastiCache or Redis Cloud — save the money.
- **SMTP / `aiosmtplib`:** `aiosmtplib` is imported only in `services/notification_service.py`, which is not imported by `main.py` or `agents/agent.py` — not needed for core demo flows (and omitted from minimal AgentCore requirements).

### 2.6 S3 document storage and AWS credentials

- `rag/storage.py` creates `boto3.client("s3", region_name=settings.aws_region)` using the **AWS SDK default credential chain**:
  1. Env vars `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` (if explicitly set)
  2. Shared AWS config/credentials files
  3. **Container/instance credentials (ECS task role, EC2 instance profile)**
- Note: `config.py` has `aws_access_key_id` / `aws_secret_access_key` fields, but `rag/storage.py` does **not** pass them to `boto3.client`. So IAM roles (ECS task role / EC2 instance profile) work automatically **as long as you do not set conflicting `AWS_ACCESS_KEY_ID` env vars**. Prefer IAM roles over static access keys.
- Set **`AWS_REGION` to your deployment region** (e.g. `us-east-1`). Its default in `config.py` is **`ap-south-1`** — if your S3 bucket is in `us-east-1` and you forget `AWS_REGION`, S3 calls go to the wrong region and fail or pay cross-region latency/egress.
- S3 object keys are `users/{user_id}/documents/...` (`services/document_upload_service.py`), so IAM policies can be scoped to `arn:aws:s3:::<bucket>/users/*`.
- S3 access is used by **FastAPI** (document upload/download/delete + ingestion loaders) and is **not called by `ask_agent` or its tools** (`knowledge_service` queries Pinecone directly). So in split mode, give S3 permissions to FastAPI's role, **not** AgentCore's role (unless you later add an S3 tool to the agent).
- Document ingestion in FastAPI (`rag/loaders.py`) uses `langchain_community.document_loaders` (`PyPDFLoader`, `Docx2txtLoader`) which need **`pypdf`**, **`docx2txt`**, and **`langchain-community`** at runtime. These ARE needed in the **FastAPI image**, but NOT in the slim AgentCore image.

---

## 3. Target split architecture (AgentCore Runtime + FastAPI on EC2/ECS)

This section describes **Option C1** (FastAPI on EC2) and **Option C2** (FastAPI on ECS Fargate). The only difference between C1 and C2 is the bottom-left box.

### 3.1 Architecture diagram

```mermaid
flowchart LR
    U[Telegram User] -->|Message / Button tap| TG[Telegram Bot API<br/>api.telegram.org]

    TG -->|HTTPS POST webhook<br/>secret-token header| EDGE[HTTPS Ingress<br/>EC2: Caddy + Let's Encrypt + EIP<br/>or ECS: ALB + ACM / Caddy + public IP]

    EDGE --> FASTAPI[FastAPI + PTB Application<br/>container port 8000<br/>uvicorn --workers 1<br/>desiredCount = 1]
    FASTAPI -->|POST /telegram/webhook<br/>puts update in update_queue,<br/>returns 200 immediately| PTB[PTB handlers &<br/>HITL Phase 2 callback handler<br/>in FastAPI process]

    PTB -->|1. Load last 20 msgs,<br/>save user msg| DB[(PostgreSQL<br/>Neon / Supabase free tier<br/>shared DB, SSL required)]
    PTB -->|2. InvokeAgentRuntime<br/>SigV4 signed by IAM role<br/>per-user runtimeSessionId| ACAPI[Amazon Bedrock AgentCore<br/>Data Plane endpoint<br/>bedrock-agentcore.region.amazonaws.com]

    subgraph AWS_AC[Amazon Bedrock AgentCore Runtime - networkMode PUBLIC]
        subgraph MICRO[Session microVM - isolated per runtimeSessionId]
            SRV[FastAPI wrapper<br/>0.0.0.0:8080<br/>POST /invocations<br/>GET /ping -> Healthy]
            AG[ask_agent<br/>ChatOpenAI + create_agent<br/>MCP tools + RAG + memory<br/>telegram.Bot for approval cards]
            SRV --> AG
        end
        ECR[(Amazon ECR<br/>ARM64 container image)]
        ACAPI -->|Pulls image via Execution Role| ECR
        ACAPI -->|Invokes session| SRV
    end

    AG -->|LLM calls HTTPS 443| OAI[OpenAI API<br/>gpt-4o-mini + text-embedding-3-small]
    AG -->|Vector search 1536d| PC[(Pinecone Serverless<br/>namespace user-id)]
    AG -->|Web search/research| TAV[Tavily API]
    AG -->|MCP Streamable HTTP<br/>OAuth bearer + refresh| MCP[Google Gmail / Calendar MCP<br/>Notion MCP]
    AG -->|Read/write OAuth, approvals,<br/>memory, traces, messages| DB
    AG -->|Only for HITL approval cards:<br/>sendMessage with inline keyboard| TG

    PTB -->|Phase 2 Allow click:<br/>atomic claim + call_mcp_tool replay| MCP
    PTB -->|Final text reply via<br/>send_long_text| TG

    FASTAPI -->|Document upload<br/>S3 PutObject| S3[(Amazon S3<br/>private bucket<br/>users/user_id/documents/...)]
    FASTAPI -->|Document ingest/loaders<br/>then Pinecone upsert| PC

    FASTAPI --> CW[CloudWatch Logs<br/>/ecs/... or docker json logs]
    AG --> CWAC[CloudWatch Logs<br/>/aws/bedrock-agentcore/runtimes/*]
```

### 3.2 Component responsibilities

| Component | Runs where | Responsibility | Must not do |
|---|---|---|---|
| **FastAPI + PTB Application** | EC2 (`:8000` behind Caddy, or ECS Fargate task) | HTTPS webhook receiver, `/health`, REST APIs (`/auth`, `/conversations`, `/integrations`, `/documents`, `/knowledge`, `/api/v1/observability`), OAuth start/callback (`/integrations/oauth/...`), PTB command & `/login` handlers, document upload + S3 upload + chunking/embedding/indexing, **HITL Phase 2 approval callback execution**, sending final text reply via `send_long_text` | Should **not** run polling (`getUpdates`) while webhook mode is active; run **1 worker / 1 task** |
| **AgentCore Runtime container** | AgentCore microVM (`0.0.0.0:8080`) | `POST /invocations` → calls `ask_agent(...)` with `user_id`, `messages`, `conversation_id`, `chat_id`, and a plain `telegram.Bot`; runs agent loop (OpenAI, MCP reads/writes up to `input_required`, RAG, Tavily, memory, observability traces); `GET /ping` → `{"status": "Healthy"}` | Must **not** call `set_webhook`, `delete_webhook`, or `getUpdates`; must **not** start PTB `Application`; must **not** run long polling |
| **Shared PostgreSQL** | Neon / Supabase (public SSL) | Source of truth for users, sessions, conversations, messages, memories, OAuth connections, approvals (`pending` → `processing` → terminal), documents, agent traces/LLM/tool events | Both sides must use the same DB + SSL |
| **S3** | AWS S3 | Original uploaded documents (`.pdf`, `.docx`, `.txt`, `.csv`, `.md`) | Private bucket, accessed via IAM roles |
| **Pinecone** | Pinecone serverless | Vector chunks per user (`namespace="user-{user_id}"`) | Index dim 1536, metric cosine |

### 3.3 End-to-end message flow (including HITL approval)

**Normal message turn:**

1. User sends a Telegram message. Telegram POSTs JSON to `https://<your-domain>/telegram/webhook` with header `X-Telegram-Bot-Api-Secret-Token: <TELEGRAM_WEBHOOK_SECRET>`.
2. FastAPI (`main.py:157–204`) validates the secret token, builds `telegram.Update.de_json(...)`, pushes it into `telegram_application.update_queue`, and returns HTTP 200 in milliseconds. Telegram is done with the HTTP request.
3. PTB's update loop (concurrency raised to 16 via Section 4.6, with a per-user lock inside the remote client so same-user turns stay sequential) dispatches to `message_handler` (`src/telegram_bot/tg/handlers.py`).
4. `message_handler` checks the user is logged in (`get_telegram_session`; otherwise replies "Please use `/login` first"), loads the conversation + last 20 messages from PostgreSQL, appends the new user message, saves it to `messages`, and closes the DB session.
5. Because `AGENTCORE_RUNTIME_ARN` is set, our remote wrapper calls `bedrock-agentcore:InvokeAgentRuntime` using the **FastAPI host/task IAM role** (SigV4, service `bedrock-agentcore`) with:
   - `agentRuntimeArn` = full runtime ARN
   - `runtimeSessionId` = deterministic SHA-256 hex string per user (64 chars, satisfies the 33–256 char limit and `[a-zA-Z0-9][a-zA-Z0-9-_]*` pattern; same user reuses warm microVM session, different users never share microVMs)
   - `contentType="application/json"`, `accept="application/json"`, `payload` = JSON with `messages`, `user_id`, `conversation_id`, `chat_id`
6. AgentCore service (inbound auth = **IAM SigV4**, default when `authorizerConfiguration` is omitted) routes to the microVM for that `runtimeSessionId`. If none exists (first message or after idle timeout), it starts a microVM from your ECR image (cold start).
7. Container's `POST /invocations` (port `8080`) calls `await ask_agent(messages, user_id, conversation_id=..., bot=<module-level telegram.Bot>, chat_id=...)`.
8. `ask_agent` resolves user's MCP connections from Postgres (decrypting tokens with shared `OAUTH_ENCRYPTION_KEY`, refreshing Google access token via `https://oauth2.googleapis.com/token` if expired), builds tools + local tools (Pinecone RAG, memory, Tavily), and runs LangChain `create_agent` with `ChatOpenAI` (`gpt-4o-mini`).
9. `/invocations` returns `{"response": "<reply text>"}`. AgentCore returns HTTP 200 with a streaming body to FastAPI. FastAPI's wrapper reads the body inside `asyncio.to_thread` (so the FastAPI event loop never blocks on boto3 sockets), saves the assistant message to `messages` in Postgres, and calls `send_long_text(message, response)` which splits long text under Telegram's 4096-character limit via `api.telegram.org`.

**Human-in-the-loop approval flow (e.g., user asks "Send an email to Alice saying ..."):**

- **Phase 1 — runs on AgentCore:**
  1. Agent calls Gmail/Calendar/Notion MCP write tool via Streamable HTTP.
  2. MCP server returns `InputRequiredResult` (`status == "input_required"` in `mcp/client.py`).
  3. `agent.py` wrapper checks `bot is not None and chat_id is not None and user_id is not None` (`agent.py:179`) — which is true in our AgentCore wrapper.
  4. `create_and_send_telegram_approval` (`services/approval_service.py:137–205`) inserts an `Approval` row (`status="pending"`, `expires_at = now + 10 minutes`, full payload including MCP `url`, `server_name`, `tool_name`, `arguments`, `request_state`, `request_key`, `options`, `chat_id`) into **shared Postgres**, then calls `await bot.send_message(chat_id=chat_id, text=..., reply_markup=build_approval_keyboard(...))`.
  5. That `bot` is a plain `telegram.Bot(token=...)` in the AgentCore container. It simply POSTs `https://api.telegram.org/bot<token>/sendMessage` over HTTPS and gets `message_id`, which is saved back into `approvals.payload.telegram_message_id`.
     - **Is a second `Bot` object safe alongside FastAPI's PTB `Bot`?** Yes. `Bot.send_message` is a stateless outbound HTTPS POST. Telegram only forbids two consumers doing `getUpdates` on one token or conflicting with a webhook. Neither process calls `getUpdates` from the AgentCore container.
  6. `ask_agent` receives a tool result telling it to tell the user an approval card is pending and nothing has executed yet, and returns that text to FastAPI, which sends it normally.
- **Phase 2 — runs on FastAPI / PTB (NOT on AgentCore):**
  1. User taps **Allow** (or **Don't allow**) on the approval card. Telegram sends a `callback_query` update to `https://<your-domain>/telegram/webhook` → FastAPI `update_queue` → PTB `CallbackQueryHandler` (pattern `^mcpappr:(\d+):(\d+)$`, registered in `tg/bot.py`).
  2. `handle_approval_callback` runs **inside FastAPI's process**, not on AgentCore. It verifies the tapping user matches the approval owner, checks expiry (`APPROVAL_TTL` = 10 minutes), and atomically claims the row via `UPDATE approvals SET status='processing' WHERE id=:id AND status='pending'` (`rowcount == 1` guard prevents double-execution).
  3. It then loads the connection via `get_connection` on **FastAPI**, decrypts/refreshes OAuth tokens using FastAPI's `OAUTH_ENCRYPTION_KEY` + `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET`, and calls `call_mcp_tool` directly (`requestState` + `inputResponses` replay) — it **does not call `ask_agent`**.
  4. It edits the Telegram message (`query.edit_message_text` or fallback `context.bot.send_message`) and records a conversation note in Postgres.

> **Why this works only with shared DB + same `OAUTH_ENCRYPTION_KEY`:** Phase 1 writes `approvals` and `oauth_connections` state on AgentCore; Phase 2 reads and claims that exact row and decrypts OAuth tokens on FastAPI. If either DB or Fernet key differs between the two, Phase 2 will not find the approval or will fail to decrypt tokens.

### 3.4 Network modes on AgentCore: `PUBLIC` vs `VPC`

| Network mode | Where microVM network sits | Reaches public APIs (OpenAI, Telegram, Google MCP, Tavily, Pinecone)? | Reaches public Postgres (Neon/Supabase)? | Reaches private VPC RDS / EC2 localhost Postgres? | Extra monthly network cost |
|---|---|---|---|---|---|
| **`PUBLIC`** (recommended for demo) | AWS-managed networking | **Yes** (built-in outbound internet, **no NAT Gateway needed from you**) | **Yes** (SSL required — Neon/Supabase handle this) | **No** — private VPC IPs and `localhost` on your EC2 are unreachable | $0 NAT cost (standard data transfer rates apply) |
| **`VPC`** (`networkModeConfig` with `subnets` + `securityGroups`) | ENIs placed in **your VPC subnets** | Only if subnets have **NAT Gateway** (private subnets) or public IP route — microVM ENIs in private subnets without NAT have **no internet route** | Only with NAT Gateway or appropriate public subnet routing | **Yes** (via VPC private IPs + security group rules) | **NAT Gateway ≈ $32.85/mo hourly + $0.045/GB data processing + Elastic IP IPv4 charges**, plus AgentCore VPC data-processing $0.006/GB (per pricing page) |

**Decision for demo:** Use `networkConfiguration={"networkMode": "PUBLIC"}` and host Postgres on **Neon free tier (or Supabase free tier)** reachable over SSL from anywhere. Do **not** put Postgres only in a local Docker container on EC2 `127.0.0.1` in Option C — AgentCore would be unable to connect to it. (In Option A/B where agent runs inside FastAPI, local Docker Postgres works because they share the same host/container network.)

> **Security note on public Postgres:** Neon and Supabase enforce TLS and require database credentials — they are designed to be internet-reachable. Use a strong generated DB password and never disable SSL. Do **not** open port `5432` publicly on an EC2 security group (`0.0.0.0/0`) just to let AgentCore reach a self-hosted Postgres — AgentCore egress IPs are dynamic, so IP allowlisting is impractical and exposing raw Postgres publicly is poor practice. Use Neon/Supabase instead.

### 3.5 Inbound authentication on AgentCore Runtime

- When `authorizerConfiguration` is **omitted** in `create_agent_runtime`, AgentCore defaults to **`AWS_IAM` (SigV4)** authentication.
- Callers (FastAPI, or you testing with AWS CLI) sign requests with AWS credentials and need IAM permission `bedrock-agentcore:InvokeAgentRuntime`.
- **Do NOT configure `authorizerConfiguration.customJWTAuthorizer` for this integration.** Per official AWS SDK docs: *"If you're integrating your agent with OAuth, you can't use the AWS SDK to call InvokeAgentRuntime. Instead, make a HTTPS request with a bearer token."* Our FastAPI client uses `boto3.client("bedrock-agentcore").invoke_agent_runtime(...)` (SigV4). Mixing JWT inbound auth with a boto3 SigV4 client causes immediate 401/403 failures.
- AgentCore Runtime endpoints are **not publicly unauthenticated URLs** in IAM mode: knowing the `agentRuntimeArn` is not enough to invoke it — valid SigV4 credentials + IAM `InvokeAgentRuntime` permission are required. There is no public `https://...` URL you need to put an ALB in front of for AgentCore.

---

## 4. Code changes required for the AgentCore split (Option C only)

> **Skip this entire section if you choose Option A1, A2, or B** (agent running in-process on EC2/ECS with FastAPI). Those options use `ask_agent` directly and need **zero** code changes.

Apply the changes in Sections 4.1–4.6 **before** building images in Sections 7–9.

### 4.1 Create `agent_runtime_entrypoint.py` (repo root — AgentCore container entrypoint)

This implements the AgentCore HTTP contract:
- Binds `0.0.0.0:8080` (default HTTP port for `serverProtocol="HTTP"`).
- `POST /invocations` accepts JSON payload, runs `ask_agent`, returns JSON `{"response": "..."}`.
- `GET /ping` returns HTTP 200 `{"status": "Healthy"}`.
  - Per the container contract: `Healthy` means healthy; `HealthyBusy` tells AgentCore to keep the session active (costs money). Do **not** return `HealthyBusy` when idle, and do **not** return a constantly advancing `time_of_last_update` (that pins sessions to `maxLifetime` and prevents idle cleanup).
- Uses a single `telegram.Bot` instance for sending approval cards (`bot.send_message` only). PTB 22.8's `HTTPXRequest` builds its internal `httpx.AsyncClient` at construction, so `send_message` works immediately; `lifespan` closes it cleanly via `await bot.shutdown()`.
- Imports `telegram_bot.models` so SQLAlchemy string `relationship(...)` references all resolve on first ORM query (the same reason `main.py` and `create_tables()` import it).
- Supports `{"action": "warmup"}` for a free pre-demo warm-up that starts/attaches a session microVM **without calling OpenAI or spending tokens**.

```python
# agent_runtime_entrypoint.py
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field
from telegram import Bot

import telegram_bot.models  # noqa: F401 - register all ORM models for relationship resolution
from telegram_bot.agents.agent import ask_agent
from telegram_bot.core.config import get_settings

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger("agentcore-entrypoint")

settings = get_settings()
_bot: Bot | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _bot
    # Outbound-only Bot API client used by approval cards (sendMessage over HTTPS).
    # Never calls getUpdates / setWebhook, so it coexists safely with FastAPI's PTB app.
    _bot = Bot(token=settings.telegram_bot_token)
    yield
    if _bot is not None:
        await _bot.shutdown()
        _bot = None


app = FastAPI(title="AgentCore Telegram Agent", lifespan=lifespan)


class InvocationRequest(BaseModel):
    action: str | None = None
    messages: list[tuple[str, str]] = Field(default_factory=list)
    user_id: int | None = None
    conversation_id: int | None = None
    chat_id: int | None = None


class InvocationResponse(BaseModel):
    response: str


@app.get("/ping")
async def ping():
    return {"status": "Healthy"}


@app.post("/invocations", response_model=InvocationResponse)
async def invocations(req: InvocationRequest):
    # Free warm-up probe: starts the session microVM and imports everything without LLM tokens.
    if req.action == "warmup":
        return InvocationResponse(response="warm")

    if req.user_id is None:
        raise HTTPException(status_code=400, detail="user_id is required")
    if not req.messages:
        raise HTTPException(status_code=400, detail="messages must be non-empty")

    try:
        reply = await ask_agent(
            messages=req.messages,
            user_id=req.user_id,
            conversation_id=req.conversation_id,
            bot=_bot,
            chat_id=req.chat_id,
        )
        return InvocationResponse(response=reply)
    except Exception as exc:
        logger.exception("ask_agent failed for user_id=%s", req.user_id)
        # AgentCore surfaces container 5xx responses to callers as HTTP 424 RuntimeClientError.
        raise HTTPException(
            status_code=500,
            detail=f"agent_failed: {type(exc).__name__}",
        ) from exc
```

### 4.2 Create `requirements-agent.txt` (slim dependencies for AgentCore only)

`pyproject.toml` lists heavy packages that the agent **never imports** — notably `chromadb` (pulls `onnxruntime`, tokenizers, grpc, etc., hundreds of MB) and `faiss-cpu` (large native wheels and numpy constraints), plus `langchain-chroma`, `langchain-tavily`, `sympy`. Shipping those in your AgentCore image makes builds slow, pushes pull time up, and worsens cold starts.

Meanwhile, watch out for **less obvious required packages**:
- `core/security.py` is imported via `approval_service` → `auth_service` → `core.security` and instantiates `PasswordHash.recommended()` at import time → needs **`pwdlib[argon2]`** and **`pyjwt`** and **`cryptography`**.
- `knowledge_service.py` imports `RecursiveCharacterTextSplitter` → needs **`langchain-text-splitters`**.
- `integrations/pinecone/client.py` imports `Pinecone` and `PineconeVectorStore` → needs **`pinecone`** and **`langchain-pinecone`**.
- `integrations/mcp/client.py` imports `httpx2` (pulled by `mcp` package via `langchain[mcp]`/`fastmcp`) and `fastmcp`, while `integrations/oauth/google.py` and `notion.py` import plain `httpx` → include **`httpx`** explicitly and `fastmcp` explicitly so `mcp`/`httpx2` resolve cleanly.

Create `requirements-agent.txt`:

```text
# Pin exact versions from your working environment for reproducible builds
# (e.g. pip freeze from .venv) once verified. Ranges below match pyproject.toml.
fastapi>=0.136.3
uvicorn>=0.49.0
pydantic-settings>=2.14.1
sqlalchemy>=2.0.50
asyncpg>=0.31.0
greenlet>=3.0.0
cryptography>=51.0.1
pyjwt>=2.14.0
pwdlib[argon2]>=0.3.1
python-telegram-bot>=22.8
httpx>=0.28.1
"langchain[mcp]>=1.4.0"
fastmcp>=4.2.0
langchain-openai>=1.3.2
langchain-text-splitters>=1.1.2
langchain-pinecone>=0.2.13
pinecone>=7.3.0
tavily-python>=0.7.26
boto3>=1.45.10
```

> **FastAPI image dependencies:** FastAPI still needs the document-ingestion packages (`pypdf`, `docx2txt`, `langchain-community`) plus `python-multipart` (form/file uploads) and `aiosmtplib` only if you wire `notification_service`. Building FastAPI's Docker image with `pip install .` from `pyproject.toml` (which includes all project dependencies) is the simplest, lowest-risk choice for FastAPI — image size on EC2/Fargate cold starts is much less sensitive than per-session microVM cold starts. Only AgentCore uses the slim `requirements-agent.txt`.

### 4.3 Create `Dockerfile.agentcore` and `.dockerignore`

- AgentCore Runtime is **ARM64 by default** (`cpuConfigurations` defaults to `[{"architecture": "ARM64"}]` and is immutable after creation). Build for `linux/arm64`. (On Runtime platform V2 you can alternatively choose X86_64 via `cpuConfigurations=[{"architecture": "X86_64"}]`, but ARM64 is cheaper on both AgentCore v2 and Fargate — just build ARM64.)
- Instead of `pip install .` (which reads `pyproject.toml` → `readme = "README.md"` and hatchling wheel build), this Dockerfile copies `src/telegram_bot` directly and sets `PYTHONPATH=/app/src`. Simple and avoids build-backend surprises.
- Runs as non-root user, 1 uvicorn worker (per-session microVMs are isolated; extra workers only add idle memory overhead).

```dockerfile
# Dockerfile.agentcore
FROM --platform=linux/arm64 python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src

WORKDIR /app

# Minimal build tools needed only if a wheel is missing on arm64 (asyncpg/pydantic/etc.
# publish manylinux aarch64 wheels, so this layer stays tiny and rarely runs).
COPY requirements-agent.txt /app/requirements-agent.txt
RUN pip install --no-cache-dir -r /app/requirements-agent.txt

# Copy application source (never copy .env — see .dockerignore)
COPY src/telegram_bot /app/src/telegram_bot
COPY agent_runtime_entrypoint.py /app/agent_runtime_entrypoint.py

# Non-root user
RUN useradd -m -u 10001 appuser && chown -R appuser:appuser /app
USER appuser

EXPOSE 8080

CMD ["uvicorn", "agent_runtime_entrypoint:app", "--host", "0.0.0.0", "--port", "8080", "--workers", "1"]
```

Create/update `.dockerignore` at the repo root (used by both AgentCore and FastAPI image builds):

```dockerignore
.git
.gitignore
.venv
venv
__pycache__
**/__pycache__
*.pyc
.env
**/.env
src/telegram_bot/.env
uploads
*.sqlite3
celerybeat-schedule.db
tests
.pytest_cache
.ruff_cache
deploy.md
draw_architecture.py
```

> **Also check `agent_runtime_entrypoint.py` locally before building (optional):**
> On your Mac you can smoke-test the wrapper routes without starting on port 8080 conflicting with anything (use a different port like `18080`, or skip local run and test directly on AgentCore). Do not run it with empty `WEBHOOK_BASE_URL` logic — it has none, so it never touches webhooks.

### 4.4 FastAPI side: add settings and an async remote client

`boto3` clients are **synchronous**. Calling `client.invoke_agent_runtime(...)` directly inside an `async def` handler would block FastAPI's single event loop — freezing HTTP requests, the webhook endpoint, and PTB's update queue for the entire duration of the LLM call (20–120 seconds). Even after `await asyncio.to_thread(client.invoke_agent_runtime, ...)` returns, calling `response["response"].read()` on the event loop would still block on downloading the body. Therefore, run **both the invoke call and `.read()` inside the same worker thread** (`asyncio.to_thread`).

We also add a **per-session `asyncio.Lock`** in the wrapper. Why?
- With `concurrent_updates=16` on PTB, a fast user could send two messages within 3 seconds.
- AgentCore serializes requests on the **same `runtimeSessionId`**; concurrent invocations to one session can return **HTTP 409 `RetryableConflictException`**, and interleaved turns scramble conversation order.
- A per-session lock lets **different users run fully in parallel**, while turns from the **same user run one after another**.

**Step A — Add settings fields in `src/telegram_bot/core/config.py` (`Settings` class):**

This is app configuration only (no DB models/schema touched). When `agentcore_runtime_arn` is empty, the app runs `ask_agent` locally in-process — this gives you a **one-env-var rollback switch**.

```python
    # --- Add inside class Settings in src/telegram_bot/core/config.py ---
    agentcore_runtime_arn: str = ""          # empty = run ask_agent in-process (local/A/B)
    agentcore_region: str = ""               # empty = fall back to aws_region
    agentcore_invoke_timeout: int = 240      # boto3 read timeout (seconds)
```

**Step B — Create `src/telegram_bot/services/agent_runtime_client.py`:**

```python
# src/telegram_bot/services/agent_runtime_client.py
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from telegram_bot.core.config import get_settings

logger = logging.getLogger(__name__)

_client = None
_locks_guard = asyncio.Lock()
_session_locks: dict[str, asyncio.Lock] = {}


def _get_client():
    global _client
    if _client is None:
        settings = get_settings()
        region = settings.agentcore_region or settings.aws_region
        _client = boto3.client(
            "bedrock-agentcore",
            region_name=region,
            config=Config(
                connect_timeout=10,
                read_timeout=settings.agentcore_invoke_timeout,
                retries={"max_attempts": 2, "mode": "standard"},
                # Optional: cap executor threads used by boto3 threadpool internally
            ),
        )
    return _client


def _session_id_for_user(user_id: int) -> str:
    # 64 hex chars: starts with [0-9a-f], satisfies min length 33 (max 256) and
    # pattern [a-zA-Z0-9][a-zA-Z0-9-_]*. Deterministic per user so their turns hit
    # the same warm microVM, unique per user for session/microVM isolation.
    return hashlib.sha256(f"tg-agent-session:{user_id}".encode("utf-8")).hexdigest()


async def _lock_for(session_id: str) -> asyncio.Lock:
    async with _locks_guard:
        lock = _session_locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            _session_locks[session_id] = lock
            # Bound memory: keep dict from growing forever on huge user counts
            if len(_session_locks) > 10000:
                _session_locks.clear()
                _session_locks[session_id] = lock
        return lock


def _invoke_sync(payload_bytes: bytes, session_id: str) -> str:
    settings = get_settings()
    client = _get_client()
    resp = client.invoke_agent_runtime(
        agentRuntimeArn=settings.agentcore_runtime_arn,
        runtimeSessionId=session_id,
        contentType="application/json",
        accept="application/json",
        qualifier="DEFAULT",
        payload=payload_bytes,
        # NOTE: do NOT pass runtimeUserId — passing it requires an extra IAM permission
        # (bedrock-agentcore:InvokeAgentRuntimeForUser) and causes AccessDenied otherwise.
    )
    raw = resp["response"].read()  # read StreamingBody inside the worker thread
    data = json.loads(raw.decode("utf-8")) if raw else {}
    if isinstance(data, dict):
        if isinstance(data.get("response"), str):
            return data["response"]
        # Fallbacks if you change response_model later
        if "output" in data and isinstance(data["output"], dict):
            return str(data["output"].get("response") or data["output"].get("text") or "")
    return str(data)


async def invoke_remote_agent(
    *,
    messages: list[tuple[str, str]],
    user_id: int,
    conversation_id: int | None = None,
    chat_id: int | None = None,
) -> str:
    session_id = _session_id_for_user(user_id)
    payload: dict[str, Any] = {
        "messages": [[role, content] for role, content in messages],
        "user_id": user_id,
        "conversation_id": conversation_id,
        "chat_id": chat_id,
    }
    payload_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    lock = await _lock_for(session_id)
    async with lock:
        try:
            return await asyncio.to_thread(_invoke_sync, payload_bytes, session_id)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "Unknown")
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            logger.error(
                "AgentCore InvokeAgentRuntime failed: code=%s http=%s user_id=%s msg=%s",
                code,
                status,
                user_id,
                exc.response.get("Error", {}).get("Message", "")[:300],
            )
            if status == 403 or code == "AccessDeniedException":
                raise RuntimeError(
                    "AgentCore access denied: check FastAPI task/instance role policy "
                    "for bedrock-agentcore:InvokeAgentRuntime on the runtime ARN."
                ) from exc
            if status == 409 or code == "RetryableConflictException":
                raise RuntimeError(
                    "Agent session is busy right now. Please resend in a few seconds."
                ) from exc
            if status == 424 or code == "RuntimeClientError":
                raise RuntimeError(
                    "Agent runtime returned an error. Check /aws/bedrock-agentcore/runtimes logs."
                ) from exc
            raise
        except BotoCoreError as exc:
            # Includes ReadTimeoutError when agent loop exceeds agentcore_invoke_timeout
            logger.error("AgentCore connection/timeout error for user_id=%s: %s", user_id, exc)
            raise RuntimeError("Agent runtime timed out or was unreachable.") from exc
```

### 4.5 Wire into `tg/handlers.py` and `services/chat_service.py` (feature-flagged)

**Edit 1 — `src/telegram_bot/tg/handlers.py`:**
- At the top, add the import:
  ```python
  from telegram_bot.services.agent_runtime_client import invoke_remote_agent
  ```
- Also add this import near the other `telegram_bot` imports in `handlers.py` (`handlers.py` does not currently import `get_settings`):
  ```python
  from telegram_bot.core.config import get_settings
  ```
- Around lines 411–418, replace the existing `try: response = await ask_agent(...) except Exception: ...` block with this feature-flagged branch:

```python
    try:
        if get_settings().agentcore_runtime_arn:
            response = await invoke_remote_agent(
                messages=langchain_messages,
                user_id=user_id,
                conversation_id=conversation_id,
                chat_id=message.chat.id if message.chat else None,
            )
        else:
            response = await ask_agent(
                messages=langchain_messages,
                user_id=user_id,
                conversation_id=conversation_id,
                bot=context.bot,
                chat_id=message.chat.id if message.chat else None,
            )
    except Exception:
        logger.exception("Agent invocation failed for user_id=%s", user_id)
        await message.reply_text(
            "Sorry, I couldn't process your message. Please try again."
        )
        return
```

(Keep `ask_agent` imported in `handlers.py` for the fallback branch.)

**Edit 2 — `src/telegram_bot/services/chat_service.py`:**
- Around line 79 (`response = await ask_agent(messages=messages, user_id=user_id)`):

```python
    if get_settings().agentcore_runtime_arn:
        response = await invoke_remote_agent(
            messages=messages,
            user_id=user_id,
            conversation_id=conversation_id,
            chat_id=None,  # REST chat has no Telegram chat context
        )
    else:
        response = await ask_agent(
            messages=messages,
            user_id=user_id,
        )
```

(Add `from telegram_bot.core.config import get_settings` and `from telegram_bot.services.agent_runtime_client import invoke_remote_agent` to `chat_service.py` imports.)

> **REST chat + HITL limitation (existing behavior):** REST `chat_service.py` never passed `bot` or `chat_id` to `ask_agent`, so MCP write actions over REST chat return `APPROVAL_REQUIRED` text rather than sending a Telegram button card. That behavior is unchanged by moving to AgentCore. Telegram chat (`handlers.py`) passes `chat_id` and gets full interactive approval cards.

### 4.6 Increase PTB update concurrency in `src/telegram_bot/tg/bot.py`

In `create_telegram_application()`:

```python
    builder = (
        Application.builder()
        .token(settings.telegram_bot_token)
        .concurrent_updates(16)
    )
```

Why 16 and not unlimited (`True` = 256)?
- Allows many users and approval button taps to be processed without waiting behind a 20-second agent call.
- For the **AgentCore split**, per-user ordering and 409 session-conflict protection are already guaranteed by the per-session `asyncio.Lock` inside `agent_runtime_client.py`.
- For **Option A/B (in-process `ask_agent`)**, different users run in parallel, while two rapid messages from the *same* user could overlap. If you run in-process with `concurrent_updates=16`, also wrap the `ask_agent` call in a small per-`user_id` lock, or use `.concurrent_updates(4)` if you prefer gentler overlap.
- Caveat on `/login` and `/register`: `ConversationHandler` state is stored per `(chat_id, user_id)`. A user who types their username and password milliseconds apart could race with `concurrent_updates > 1`. During a demo, typing a username then a password naturally takes seconds, so this is rarely an issue; just don't script two automated messages 10ms apart through `/login`.

### 4.7 Timeout budget across the stack

| Hop | Timeout setting | Recommended value for demo | Why |
|---|---|---|---|
| Per LLM call inside `ask_agent` | `MODEL_TIMEOUT` (`config.py` default `30`) | `30` (or `45` if seeing slow OpenAI responses) | Single OpenAI HTTP request timeout. An agent turn can make **multiple** LLM calls sequentially. |
| Tavily `research_topic` tool | Hard-coded deadline in `agents/tools.py` | Polls up to **90 seconds** (plus wrap-up LLM call) | One `research_topic` call alone can push total turn time past **120 seconds**. |
| FastAPI → AgentCore boto3 client | `agentcore_invoke_timeout` (`read_timeout` in `Config`) + CLI `--cli-read-timeout` | **`240`** seconds (AWS CLI default is only **60s** — must override on CLI tests!) | Covers microVM cold start + multi-tool loop + possible 90s research poll. |
| PTB webhook HTTP request from Telegram | Telegram's HTTP client | Unaffected — FastAPI returns immediately after `update_queue.put` | `main.py` never awaits `ask_agent` inside the webhook HTTP handler. |
| Caddy reverse proxy on EC2 | Caddy `reverse_proxy` default | Fine as-is for webhooks; for REST `/chat` set `transport http { read_timeout 300s }` if needed | Only matters for synchronous REST endpoints (`POST` chat, document upload of large PDFs), not Telegram webhooks. |
| ALB idle timeout on ECS | Target group / load balancer `idle_timeout.timeout_seconds` (default **60**) | `120` or `180` if testing synchronous REST `/chat` through ALB | Webhook path returns immediately so 60s default is fine for webhooks, but sync REST `/chat` can exceed 60s. |

---

## 5. Shared AWS & external prerequisites

These steps are shared by all options. Run commands on your Mac terminal with **AWS CLI v2** and **Docker Desktop** installed. Never paste `.env` contents or secret values into shell history or docs.

### 5.1 AWS account, region, and credentials

1. Install/verify tools:
   ```bash
   aws --version          # want aws-cli/2.x
   docker version
   docker buildx version
   python3 --version      # 3.11 recommended locally
   ```
2. Configure AWS credentials for your **deployer identity** (an IAM user or IAM role with admin-ish setup rights for the initial resource creation — tighten to specific policies listed in Section 6.2 afterwards):
   ```bash
   aws configure          # or: export AWS_PROFILE=your-profile
   aws sts get-caller-identity
   ```
3. Choose one region and use it consistently for **ECR, S3 bucket, AgentCore Runtime, EC2/ECS, CloudWatch Logs**. Recommended: **`us-east-1`** (cheapest list prices, Pinecone Starter default region, AgentCore Runtime available; verify AgentCore Runtime is enabled in your chosen region in the AWS Console if you pick another region).
   ```bash
   export AWS_REGION="us-east-1"
   export AWS_ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
   export ECR_REGISTRY="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
   export AGENT_ECR_REPO="tg-agentcore-agent"
   export API_ECR_REPO="tg-fastapi-app"
   export S3_BUCKET="telegram-ai-docs-${AWS_ACCOUNT_ID}"
   export RUNTIME_NAME="telegram_ai_agent_demo"   # pattern: [a-zA-Z][a-zA-Z0-9_]{0,47} (no hyphens)
   export AGENT_RUNTIME_ARN=""                    # filled after Section 7.3

   echo "Account=$AWS_ACCOUNT_ID Region=$AWS_REGION"
   ```

> **Service quotas check:** Before a demo, open **Service Quotas** in `AWS_REGION` and check:
> - **EC2:** "Running On-Demand Standard (A, C, D, H, I, M, R, T, Z) instances" vCPUs (default new accounts sometimes have low quotas; `t4g.small` uses **2 vCPUs**). Note `t4g` is Graviton (ARM) — check **Running On-Demand Standard** quota and also confirm `t4g` isn't separately limited.
> - **Bedrock AgentCore Runtime:** runtime count / session quotas if you plan >10–50 concurrent demo users.
> - **EC2-VPC / Elastic IPs:** "EC2-VPC Elastic IPs" quota (default 5).

### 5.2 Set a billing budget alert FIRST (5 minutes, saves demos from surprise bills)

Create a monthly cost budget (e.g., `$10` or `$20`) that emails you at 50% and 100% of budget:

```bash
export ALERT_EMAIL="you@example.com"   # replace with your email, then confirm the AWS Budgets SNS/email subscription if prompted

cat > /tmp/demo-budget.json <<EOF
{
  "BudgetName": "TelegramDemoMonthlyBudget",
  "BudgetLimit": { "Amount": "10", "Unit": "USD" },
  "TimeUnit": "MONTHLY",
  "BudgetType": "COST",
  "CostTypes": {
    "IncludeTax": true,
    "IncludeSubscription": true,
    "UseBlended": false
  },
  "NotificationsWithSubscribers": [
    {
      "Notification": {
        "NotificationType": "ACTUAL",
        "ComparisonOperator": "GREATER_THAN",
        "Threshold": 50,
        "ThresholdType": "PERCENTAGE"
      },
      "Subscribers": [{ "SubscriptionType": "EMAIL", "Address": "${ALERT_EMAIL}" }]
    },
    {
      "Notification": {
        "NotificationType": "ACTUAL",
        "ComparisonOperator": "GREATER_THAN",
        "Threshold": 100,
        "ThresholdType": "PERCENTAGE"
      },
      "Subscribers": [{ "SubscriptionType": "EMAIL", "Address": "${ALERT_EMAIL}" }]
    }
  ]
}
EOF

aws budgets create-budget --account-id "$AWS_ACCOUNT_ID" --budget file:///tmp/demo-budget.json
rm -f /tmp/demo-budget.json
```

Also open **AWS Cost Explorer → Cost allocation tags / daily view** during the demo week to spot unexpected per-hour charges early (Budget alerts can lag by ~8–24 hours).

### 5.3 Pinecone serverless index (free Starter tier)

You need a separate **Pinecone account** (free Starter tier is sufficient — 1–2 GB storage free serverless index, no AWS bill):

- Create an index (name matching `PINECONE_INDEX_NAME`, default `telegram-ai-agent`):
  - **Type:** Serverless (Pinecone dashboard → *Create index* → Serverless)
  - **Dimension:** **`1536`** (must match OpenAI `text-embedding-3-small`)
  - **Metric:** **`cosine`**
  - **Cloud / Region:** AWS `us-east-1` (Pinecone Starter free tier is hosted on Pinecone's AWS account — it does not need to be your AWS account or region, though `us-east-1` is closest to our recommended AWS region).

Or create it via Python from your Mac (uses your `PINECONE_API_KEY` from environment, never hardcoded):

```bash
export PINECONE_API_KEY="paste-your-pinecone-key-here"  # or export from your local shell env first
python3 - <<'PY'
import os
from pinecone import Pinecone, ServerlessSpec

pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
name = "telegram-ai-agent"
existing = [i.name for i in pc.list_indexes()]
if name not in existing:
    pc.create_index(
        name=name,
        dimension=1536,
        metric="cosine",
        spec=ServerlessSpec(cloud="aws", region="us-east-1"),
    )
    print("Created index:", name)
else:
    print("Index already exists:", name)
PY
```

Save `PINECONE_API_KEY` and `PINECONE_INDEX_NAME` for the env files in Sections 7–9.

### 5.4 S3 bucket (for FastAPI document uploads) and ECR repositories

Create S3 bucket and block all public access:

```bash
if [ "$AWS_REGION" = "us-east-1" ]; then
  aws s3api create-bucket --bucket "$S3_BUCKET" --region "$AWS_REGION"
else
  aws s3api create-bucket --bucket "$S3_BUCKET" --region "$AWS_REGION" \
    --create-bucket-configuration LocationConstraint="$AWS_REGION"
fi

aws s3api put-public-access-block \
  --bucket "$S3_BUCKET" \
  --region "$AWS_REGION" \
  --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
```

Create ECR repositories and a lifecycle policy (keep last 5 images so old multi-hundred-MB layers do not pile up at `$0.10/GB-month`):

```bash
cat > /tmp/ecr-lifecycle.json <<'EOF'
{
  "rules": [
    {
      "rulePriority": 1,
      "description": "Keep only the last 5 images",
      "selection": {
        "tagStatus": "any",
        "countType": "imageCountMoreThan",
        "countNumber": 5
      },
      "action": { "type": "expire" }
    }
  ]
}
EOF

for REPO in "$AGENT_ECR_REPO" "$API_ECR_REPO"; do
  aws ecr create-repository \
    --repository-name "$REPO" \
    --region "$AWS_REGION" \
    --image-tag-mutability MUTABLE \
    >/dev/null 2>&1 || echo "Repository $REPO may already exist"

  aws ecr put-lifecycle-policy \
    --repository-name "$REPO" \
    --region "$AWS_REGION" \
    --lifecycle-policy-text file:///tmp/ecr-lifecycle.json >/dev/null
done
rm -f /tmp/ecr-lifecycle.json
```

Log Docker in to ECR:

```bash
aws ecr get-login-password --region "$AWS_REGION" | \
  docker login --username AWS --password-stdin "$ECR_REGISTRY"
```

### 5.5 PostgreSQL database (Neon free tier — strongly recommended for all AWS demos)

Use **Neon** (or Supabase) free Postgres so:
- It costs **$0/month** on the free tier (no RDS instance, no EBS gp storage minimum bill).
- Both FastAPI (EC2 or ECS) and **AgentCore Runtime in `PUBLIC` mode** can reach it over SSL from anywhere.
- Data survives EC2 replacement, task redeployments, and Docker container cleanup.

**Steps on Neon (https://neon.tech):**
1. Sign up → **Create project**.
2. Project name `telegram-demo`, Postgres version `16` (or default), region **AWS US East (N. Virginia)** (closest to `us-east-1` → lowest latency per query).
3. Database name: `telegram_bot` (default in `config.py`), role/user: e.g. `neondb_owner` (or create a dedicated user).
4. In the Neon **Connection Details** panel:
   - Choose **Direct connection** (host **without** `-pooler`) to avoid PgBouncer transaction-mode prepared-statement collisions with asyncpg (Section 2.3).
   - Copy host, user, password, database.
5. Build your `DATABASE_URL` by replacing the scheme with `postgresql+asyncpg://`:

```text
DATABASE_URL=postgresql+asyncpg://<USER>:<URL_ENCODED_PASSWORD>@<HOST>/<DBNAME>?sslmode=require
DATABASE_SSL=true
```

- Special characters in password (`@`, `:`, `/`, `#`, `%`) must be **URL-encoded** (e.g., `@` → `%40`, `#` → `%23`) so `make_url()` in `database.py` parses host/port/password correctly. Simplest: reset/generate a hex-only or alphanumeric password in Neon so URL-encoding is never an issue.
- `?sslmode=require` is optional because `core/database.py` strips it and auto-enables `ssl="require"` for non-local hosts, but keeping it or setting `DATABASE_SSL=true` is clear and safe.

> **If you insist on RDS instead:** create `db.t4g.micro` PostgreSQL, publicly accessible = **No** if FastAPI is in a VPC — then FastAPI can reach it, but **AgentCore `PUBLIC` mode cannot**. You would have to either make RDS publicly accessible (with SG allowing `0.0.0.0/0` on 5432 — risky, don't do this) or run AgentCore in `VPC` mode inside the same VPC plus a **NAT Gateway (~$33–38/mo)** so AgentCore can still reach OpenAI and Telegram. Use Neon/Supabase free tier and skip all of that for a demo.

### 5.6 Generate required secrets (never reuse local defaults)

Generate once and store in a password manager (you must reuse the **exact same** values on redeploys or tokens/sessions break):

```bash
# 1. JWT signing secret (64 hex chars)
openssl rand -hex 32

# 2. Telegram webhook secret (1-256 chars, A-Z, a-z, 0-9, _ and - per Telegram)
openssl rand -hex 32

# 3. Fernet key for OAUTH_ENCRYPTION_KEY (32-byte urlsafe base64) - run in repo .venv or any env with cryptography
python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Keep these three values safe:
- **`JWT_SECRET_KEY`** — rotating it logs out active JWT users (minor for demo, still generate once).
- **`TELEGRAM_WEBHOOK_SECRET`** — must match what FastAPI passes to `set_webhook` (`main.py` reads it from `Settings` at startup, so restarting FastAPI after changing it updates Telegram's stored secret automatically).
- **`OAUTH_ENCRYPTION_KEY`** — rotating it makes **all previously saved Google/Notion OAuth tokens undecryptable**; users would have to `/connect` again.

---

## 6. IAM permissions, roles, and trust policies

AgentCore has **two distinct IAM relationships** that people constantly mix up:

1. **Inbound auth (who can call the runtime):** controlled by AgentCore `authorizerConfiguration` (default `AWS_IAM` SigV4) **plus the caller's IAM policy** (`bedrock-agentcore:InvokeAgentRuntime` on FastAPI's EC2 instance role or ECS **task role**). This is **not** the AgentCore execution role.
2. **Execution role (`roleArn` on `create_agent_runtime`):** what AWS AgentCore and your **container code** can do on your behalf — pull your ECR image, write CloudWatch logs, emit AgentCore metrics, send X-Ray telemetry, and optionally read Secrets Manager / S3 / invoke Bedrock models. It is assumed by the AWS service principal **`bedrock-agentcore.amazonaws.com`**, **not** by your container using an instance profile (containers in AgentCore do not automatically receive the execution role as their container AWS credential chain in all cases — see the IAM credential note in Section 6.3).

### 6.1 Roles overview

| Role | Assumed by (trust principal) | Purpose | What it needs for THIS project |
|---|---|---|---|
| **AgentCore Execution Role** (e.g. `TgAgentCoreExecRole`) | `bedrock-agentcore.amazonaws.com` (with `SourceAccount` + `SourceArn` conditions) | Runtime control plane + agent container operations | ECR pull on agent repo, CloudWatch Logs on `/aws/bedrock-agentcore/runtimes/*`, X-Ray, CloudWatch `PutMetricData` (`bedrock-agentcore` namespace). **Optional:** Secrets Manager `GetSecretValue` (only if code fetches secrets via boto3 at boot), S3 read (not needed by current agent tools), `bedrock:InvokeModel` (not needed — app uses OpenAI) |
| **FastAPI IAM Role — EC2** (instance profile, e.g. `TgFastApiEc2Role`) | `ec2.amazonaws.com` | FastAPI app permissions on EC2 | `bedrock-agentcore:InvokeAgentRuntime` on runtime ARN (split only), S3 object read/write/delete on `users/*`, ECR pull on API repo (if pulling prebuilt image from ECR) |
| **FastAPI ECS Task Role** (e.g. `TgFastApiTaskRole`) | `ecs-tasks.amazonaws.com` | Application-level AWS permissions for containers in the ECS task | Same as EC2 role above: `InvokeAgentRuntime` (split only) + S3 `users/*` |
| **FastAPI ECS Task Execution Role** (we name it `TgEcsTaskExecutionRole`) | `ecs-tasks.amazonaws.com` | ECS **agent** (outside your app) pulling images, shipping logs, fetching `secrets` into env vars | AWS managed `AmazonECSTaskExecutionRolePolicy` (ECR pull auth/images + CloudWatch logs for container stdout) + `ssm:GetParameters` (or `secretsmanager:GetSecretValue` / `kms:Decrypt` for custom CMK) **only if** you use ECS `secrets` |
| **Deployer identity** (your IAM user/role on Mac) | IAM user / SSO role | Runs `aws` CLI, pushes to ECR, creates runtime & roles | `BedrockAgentCoreFullAccess` (AWS managed policy) for runtime create/update/invoke + scoped IAM role creation & `iam:PassRole` on the roles above + ECR push + EC2/ECS/VPC perms |

### 6.2 Deployer permissions (for your Mac credentials)

For quick setup, attach AWS managed `BedrockAgentCoreFullAccess` plus EC2/ECR management permissions to your deployer IAM user/role, **and** ensure it can create/pass the specific roles below. Minimum additional inline policy for IAM role creation/passing (save as `deployer-iam-policy.json`):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ManageProjectRoles",
      "Effect": "Allow",
      "Action": [
        "iam:CreateRole",
        "iam:DeleteRole",
        "iam:GetRole",
        "iam:PutRolePolicy",
        "iam:DeleteRolePolicy",
        "iam:GetRolePolicy",
        "iam:AttachRolePolicy",
        "iam:DetachRolePolicy",
        "iam:ListAttachedRolePolicies",
        "iam:ListRolePolicies",
        "iam:CreateInstanceProfile",
        "iam:DeleteInstanceProfile",
        "iam:AddRoleToInstanceProfile",
        "iam:RemoveRoleFromInstanceProfile",
        "iam:GetInstanceProfile",
        "iam:TagRole"
      ],
      "Resource": [
        "arn:aws:iam::__AWS_ACCOUNT_ID__:role/Tg*",
        "arn:aws:iam::__AWS_ACCOUNT_ID__:instance-profile/Tg*"
      ]
    },
    {
      "Sid": "PassOnlyProjectRoles",
      "Effect": "Allow",
      "Action": "iam:PassRole",
      "Resource": "arn:aws:iam::__AWS_ACCOUNT_ID__:role/Tg*"
    }
  ]
}
```

Attach managed policies for convenience (or scope manually if your org requires it):
```bash
aws iam attach-user-policy --user-name "<YOUR_DEPLOYER_IAM_USER>" \
  --policy-arn arn:aws:iam::aws:policy/BedrockAgentCoreFullAccess
# Also needed for ECR push and resource creation (or use PowerUser policies if already attached):
aws iam attach-user-policy --user-name "<YOUR_DEPLOYER_IAM_USER>" \
  --policy-arn arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryPowerUser
```
Skip these `attach-user-policy` commands if your IAM identity already has AdministratorAccess. If using an IAM role rather than user, replace `--user-name` with `aws iam attach-role-policy --role-name`.

### 6.3 AgentCore Execution Role (trust + policy + CLI)

Create a working directory for infra files and a small **portable JSON placeholder renderer** (works on macOS and Linux without `envsubst`):

```bash
mkdir -p infra/iam

# Helper: render __TOKEN__ placeholders from environment variables into output file
render_json() {
  python3 - "$1" "$2" <<'PY'
import os, sys
src, dst = sys.argv[1], sys.argv[2]
text = open(src).read()
tokens = [
    "AWS_ACCOUNT_ID", "AWS_REGION", "S3_BUCKET", "AGENT_ECR_REPO", "API_ECR_REPO",
    "RUNTIME_NAME", "AGENT_RUNTIME_ARN", "DB_SECRET_ARN", "APP_SECRETS_ARN",
]
missing = []
for t in tokens:
    tok = "__" + t + "__"
    if tok in text and not os.environ.get(t):
        missing.append(t)
    text = text.replace(tok, os.environ.get(t, ""))
if missing:
    sys.exit(f"Missing required env vars for {src}: {', '.join(missing)}")
open(dst, "w").write(text)
PY
}
```

#### 6.3.1 Trust policy — `infra/iam/agentcore-trust-policy.json`

Exact official service principal `bedrock-agentcore.amazonaws.com`, restricted by your account ID and region's AgentCore ARNs (prevents cross-account confused-deputy use of your role):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Service": "bedrock-agentcore.amazonaws.com"
      },
      "Action": "sts:AssumeRole",
      "Condition": {
        "StringEquals": {
          "aws:SourceAccount": "__AWS_ACCOUNT_ID__"
        },
        "ArnLike": {
          "aws:SourceArn": "arn:aws:bedrock-agentcore:__AWS_REGION__:__AWS_ACCOUNT_ID__:*"
        }
      }
    }
  ]
}
```

#### 6.3.2 Execution policy (baseline — required for ECR pull, logs, metrics, X-Ray) — `infra/iam/agentcore-exec-policy.json`

Strictly valid JSON (no comments inside JSON files):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "EcrAuthToken",
      "Effect": "Allow",
      "Action": ["ecr:GetAuthorizationToken"],
      "Resource": "*"
    },
    {
      "Sid": "EcrPullAgentImage",
      "Effect": "Allow",
      "Action": [
        "ecr:BatchCheckLayerAvailability",
        "ecr:BatchGetImage",
        "ecr:GetDownloadUrlForLayer"
      ],
      "Resource": "arn:aws:ecr:__AWS_REGION__:__AWS_ACCOUNT_ID__:repository/__AGENT_ECR_REPO__"
    },
    {
      "Sid": "CloudWatchLogsGroupManagement",
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogGroup",
        "logs:DescribeLogGroups",
        "logs:PutResourcePolicy"
      ],
      "Resource": "*"
    },
    {
      "Sid": "CloudWatchLogsWrite",
      "Effect": "Allow",
      "Action": [
        "logs:CreateLogStream",
        "logs:DescribeLogStreams",
        "logs:PutLogEvents"
      ],
      "Resource": [
        "arn:aws:logs:__AWS_REGION__:__AWS_ACCOUNT_ID__:log-group:/aws/bedrock-agentcore/runtimes/*",
        "arn:aws:logs:__AWS_REGION__:__AWS_ACCOUNT_ID__:log-group:/aws/bedrock-agentcore/runtimes/*:*"
      ]
    },
    {
      "Sid": "XRayTelemetry",
      "Effect": "Allow",
      "Action": [
        "xray:PutTraceSegments",
        "xray:PutTelemetryRecords",
        "xray:GetSamplingRules",
        "xray:GetSamplingTargets"
      ],
      "Resource": "*"
    },
    {
      "Sid": "AgentCoreMetrics",
      "Effect": "Allow",
      "Action": ["cloudwatch:PutMetricData"],
      "Resource": "*",
      "Condition": {
        "StringEquals": {
          "cloudwatch:namespace": "bedrock-agentcore"
        }
      }
    }
  ]
}
```

**What this deliberately omits (and why):**
- **No `bedrock:InvokeModel`**: `agents/agent.py` uses OpenAI's `ChatOpenAI` over HTTPS with `OPENAI_API_KEY`, not Amazon Bedrock models. Adding `bedrock:InvokeModel` is harmless if you plan to switch to Bedrock models — optional snippet below.
- **No S3 permissions**: `ask_agent`'s tools query Pinecone, memory in Postgres, Tavily, and MCP servers — none call S3. Document S3 upload/download runs on FastAPI. Only add S3 read if you later give the agent an S3-reading tool (optional snippet below).
- **No `secretsmanager:GetSecretValue` for env vars passed in `environmentVariables`**: When you pass values in `CreateAgentRuntime`'s `environmentVariables` map, AgentCore sets them directly in the microVM environment — the container does **not** call Secrets Manager to read them.
- **Important note on container AWS credentials:** In AgentCore Runtime, **do not assume `boto3.client("s3")` or `boto3.client("secretsmanager")` inside the container automatically gets the execution role's credentials via an instance metadata endpoint.** AgentCore injects credentials/identity differently from EC2/ECS. Consequences for this codebase:
  1. Agent code doesn't call `boto3` at all (except optional secret fetching) — all external services (OpenAI, Pinecone, Tavily, Telegram, Google/Notion MCP) use **API keys / OAuth tokens from env vars**. So this doesn't affect normal operation.
  2. If you choose to fetch secrets from Secrets Manager at container startup via `boto3.client("secretsmanager")` and hit `Unable to locate credentials`, either pass secrets via `environmentVariables` (simplest for demo — Section 7.3) or attach AgentCore's outbound credential/workload-identity mechanism. For a live demo, **`environmentVariables` + tight IAM on `bedrock-agentcore:GetAgentRuntime` is by far the simplest path** (trade-off documented in Section 7.3).

#### 6.3.3 Optional permission blocks (attach as extra inline policies ONLY if needed)

- **Only if you switch LLM to Bedrock** (`agentcore-exec-bedrock-optional.json`):
  ```json
  {
    "Version": "2012-10-17",
    "Statement": [
      {
        "Sid": "InvokeBedrockModels",
        "Effect": "Allow",
        "Action": [
          "bedrock:InvokeModel",
          "bedrock:InvokeModelWithResponseStream"
        ],
        "Resource": [
          "arn:aws:bedrock:__AWS_REGION__::foundation-model/*",
          "arn:aws:bedrock:__AWS_REGION__:__AWS_ACCOUNT_ID__:inference-profile/*"
        ]
      }
    ]
  }
  ```
  (Also requires rewriting `agents/agent.py` `ChatOpenAI` to `ChatBedrockConverse` / `langchain-aws` — not done here.)

- **Only if you later add S3 access to agent tools** (`agentcore-exec-s3-optional.json`):
  ```json
  {
    "Version": "2012-10-17",
    "Statement": [
      {
        "Sid": "ReadUserDocuments",
        "Effect": "Allow",
        "Action": ["s3:GetObject"],
        "Resource": "arn:aws:s3:::__S3_BUCKET__/users/*"
      }
    ]
  }
  ```

- **Only if your entrypoint fetches secrets from Secrets Manager at startup** (`agentcore-exec-secrets-optional.json`):
  ```json
  {
    "Version": "2012-10-17",
    "Statement": [
      {
        "Sid": "ReadAppSecrets",
        "Effect": "Allow",
        "Action": ["secretsmanager:GetSecretValue"],
        "Resource": "__APP_SECRETS_ARN__"
      }
    ]
  }
  ```
  > **Python import-order gotcha if fetching secrets at boot:** In this codebase `settings = get_settings()` (which is `lru_cache`d) runs **at module import time** in `core/config.py`, `core/database.py`, `core/security.py`, `rag/storage.py`, `agents/tools.py`, etc. If you fetch secrets from Secrets Manager at container startup, you must set `os.environ[...]` values **before any `from telegram_bot...` import runs** (put secret-fetching code at the very top of `agent_runtime_entrypoint.py` before importing `telegram_bot` modules, or in a wrapper `boot.py` module that populates `os.environ` and then calls `uvicorn.run("agent_runtime_entrypoint:app", ...)`). Otherwise `Settings` caches empty/old values and ignores the fetched secrets.

#### 6.3.4 Create the AgentCore execution role via AWS CLI

```bash
export EXEC_ROLE_NAME="TgAgentCoreExecRole"
render_json infra/iam/agentcore-trust-policy.json /tmp/ac-trust.json
render_json infra/iam/agentcore-exec-policy.json /tmp/ac-exec.json

aws iam create-role \
  --role-name "$EXEC_ROLE_NAME" \
  --assume-role-policy-document file:///tmp/ac-trust.json \
  --description "Execution role for Telegram AI Agent on AgentCore Runtime" \
  --tags Key=project,Value=telegram-ai-demo

aws iam put-role-policy \
  --role-name "$EXEC_ROLE_NAME" \
  --policy-name TgAgentCoreExecPolicy \
  --policy-document file:///tmp/ac-exec.json

rm -f /tmp/ac-trust.json /tmp/ac-exec.json

export AGENTCORE_EXEC_ROLE_ARN="$(aws iam get-role --role-name "$EXEC_ROLE_NAME" --query 'Role.Arn' --output text)"
echo "Execution role: $AGENTCORE_EXEC_ROLE_ARN"

# Allow IAM changes to propagate before AgentCore tries to assume the role
sleep 15
```

### 6.4 FastAPI application role policy (`InvokeAgentRuntime` + S3)

This policy attaches to **FastAPI's runtime role** — i.e., **EC2 instance profile role** (Section 6.5) or **ECS Task Role** (Section 9.1).

Save `infra/iam/fastapi-app-policy.json`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "InvokeAgentCoreRuntime",
      "Effect": "Allow",
      "Action": ["bedrock-agentcore:InvokeAgentRuntime"],
      "Resource": "__AGENT_RUNTIME_ARN__"
    },
    {
      "Sid": "S3DocumentObjectAccess",
      "Effect": "Allow",
      "Action": [
        "s3:PutObject",
        "s3:GetObject",
        "s3:DeleteObject"
      ],
      "Resource": "arn:aws:s3:::__S3_BUCKET__/users/*"
    },
    {
      "Sid": "S3ListBucketForHealth",
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": "arn:aws:s3:::__S3_BUCKET__"
    }
  ]
}
```

Notes:
- `__AGENT_RUNTIME_ARN__` is the full runtime ARN including its 10-character suffix, e.g. `arn:aws:bedrock-agentcore:us-east-1:123456789012:runtime/telegram_ai_agent_demo-a1b2c3d4e5`. So you normally attach this **after Section 7.3** when the ARN is known (or re-run `put-role-policy` / `put-role-policy` overwrite after creating the runtime). The ARN is not a secret.
- Do **not** add `bedrock-agentcore:InvokeAgentRuntimeForUser` unless you pass `runtimeUserId` (`X-Amzn-Bedrock-AgentCore-Runtime-User-Id`). Our client does not pass it, so `InvokeAgentRuntime` alone suffices.
- If you choose **Option A1/A2/B (agent in-process on FastAPI, `AGENTCORE_RUNTIME_ARN` empty)**, FastAPI never calls AgentCore — you can omit the `InvokeAgentCoreRuntime` statement and keep only the S3 statements.

### 6.5 FastAPI role on EC2 (instance role + instance profile)

Run this when deploying FastAPI to EC2 (Options A1 and C1). Creates role `TgFastApiEc2Role` and instance profile `TgFastApiEc2Profile`:

```bash
export EC2_ROLE_NAME="TgFastApiEc2Role"
export EC2_INSTANCE_PROFILE="TgFastApiEc2Profile"

cat > /tmp/ec2-trust.json <<'EOF'
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": { "Service": "ec2.amazonaws.com" },
      "Action": "sts:AssumeRole"
    }
  ]
}
EOF

aws iam create-role \
  --role-name "$EC2_ROLE_NAME" \
  --assume-role-policy-document file:///tmp/ec2-trust.json \
  --tags Key=project,Value=telegram-ai-demo 2>/dev/null || echo "Role $EC2_ROLE_NAME already exists"

# Optional: add ECR pull permissions if EC2 will pull prebuilt images from ECR (recommended)
cat > /tmp/ec2-ecr-policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["ecr:GetAuthorizationToken"],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": ["ecr:BatchCheckLayerAvailability", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"],
      "Resource": "arn:aws:ecr:${AWS_REGION}:${AWS_ACCOUNT_ID}:repository/${API_ECR_REPO}"
    }
  ]
}
EOF
aws iam put-role-policy --role-name "$EC2_ROLE_NAME" --policy-name TgEc2EcrPull --policy-document file:///tmp/ec2-ecr-policy.json

# S3 access always; also add InvokeAgentRuntime if AGENT_RUNTIME_ARN is set
if [ -n "$AGENT_RUNTIME_ARN" ]; then
  export S3_BUCKET="$S3_BUCKET"
  render_json infra/iam/fastapi-app-policy.json /tmp/fastapi-app-policy.json
  aws iam put-role-policy --role-name "$EC2_ROLE_NAME" --policy-name TgFastApiAppPolicy --policy-document file:///tmp/fastapi-app-policy.json
else
  cat > /tmp/s3-only-policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::${S3_BUCKET}/users/*"
    },
    {
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": "arn:aws:s3:::${S3_BUCKET}"
    }
  ]
}
EOF
  aws iam put-role-policy --role-name "$EC2_ROLE_NAME" --policy-name TgFastApiS3Only --policy-document file:///tmp/s3-only-policy.json
fi

aws iam create-instance-profile --instance-profile-name "$EC2_INSTANCE_PROFILE" 2>/dev/null || true
aws iam add-role-to-instance-profile --instance-profile-name "$EC2_INSTANCE_PROFILE" --role-name "$EC2_ROLE_NAME"

rm -f /tmp/ec2-trust.json /tmp/ec2-ecr-policy.json /tmp/fastapi-app-policy.json /tmp/s3-only-policy.json
echo "Instance profile ready: $EC2_INSTANCE_PROFILE"
sleep 10
```

> **Order dependency:** `render_json` for `fastapi-app-policy.json` needs `AGENT_RUNTIME_ARN` exported. So either run Section 7 (AgentCore deployment) **before** attaching the final FastAPI role policy, or run Section 6.5 once with `AGENT_RUNTIME_ARN=""` for S3 and re-run the `put-role-policy` block after Section 7.3 completes. Section 8.1 reminds you to verify it.

---

## 7. Deploying the agent on Amazon Bedrock AgentCore Runtime

This section is for **Option C1 and C2** (split architecture). Skip to Section 8 or Section 9 with `AGENTCORE_RUNTIME_ARN=""` if running in-process.

### 7.1 Build and push the ARM64 agent image to ECR

Make sure you have created (from Section 4):
- `agent_runtime_entrypoint.py` (repo root)
- `requirements-agent.txt` (repo root)
- `Dockerfile.agentcore` (repo root)
- `.dockerignore`

Build for **`linux/arm64`** (AgentCore default CPU architecture):

```bash
docker buildx create --use --name tgbuilder 2>/dev/null || docker buildx use tgbuilder
docker buildx inspect --bootstrap >/dev/null

export AGENT_IMAGE_TAG="v1"
export AGENT_IMAGE_URI="${ECR_REGISTRY}/${AGENT_ECR_REPO}:${AGENT_IMAGE_TAG}"

docker buildx build \
  --platform linux/arm64 \
  -f Dockerfile.agentcore \
  -t "$AGENT_IMAGE_URI" \
  --push \
  .
```

Verify the image manifest is ARM64 and uploaded:

```bash
docker buildx imagetools inspect "$AGENT_IMAGE_URI"
aws ecr describe-images --repository-name "$AGENT_ECR_REPO" --region "$AWS_REGION" \
  --query 'imageDetails[].{Tags:imageTags,Digest:imageDigest,Pushed:imagePushedAt}'
```

> **Building on Intel Mac vs Apple Silicon:** On Apple Silicon (`arm64`), building `linux/arm64` runs natively (fast). On an Intel Mac (`amd64`), Docker Desktop uses QEMU emulation for `linux/arm64`; Python wheels (`manylinux2014_aarch64`) download directly without compiling, so it still works. If cross-building is slow or flaky on your laptop, you can also build on an ARM64 EC2 instance or with AWS CodeBuild (`starter-toolkit` `agentcore launch` uses CodeBuild remote ARM64 builds when local Docker architecture doesn't match).

### 7.2 Load your environment values locally (without printing secrets)

`deploy_agentcore.py` below reads variables from your current shell environment and passes an **explicit whitelist** into AgentCore `environmentVariables`. It never dumps your whole shell environment and never prints secret values.

If your values are currently in `src/telegram_bot/.env`, load them into your shell session like this (zsh/bash on macOS):

```bash
# Only source a file you trust. For a split AWS demo, DATABASE_URL here must be
# the PUBLIC SSL Postgres URL (Neon/Supabase), NOT localhost, and BACKEND_BASE_URL /
# WEBHOOK_BASE_URL / TELEGRAM_BOT_TOKEN should be the AWS demo bot & domain values.
set -a
source src/telegram_bot/.env
set +a

# Override values that must point at production (AgentCore + FastAPI shared):
export APP_ENV="production"
export DATABASE_URL="postgresql+asyncpg://<USER>:<PASSWORD>@<NEON_HOST>/<DBNAME>?sslmode=require"
export DATABASE_SSL="true"
export BACKEND_BASE_URL="https://<YOUR_PRODUCTION_DOMAIN>"   # e.g. https://demo.example.com or duckdns host
export TELEGRAM_BOT_TOKEN="<YOUR_DEDICATED_AWS_DEMO_BOT_TOKEN>"
export OAUTH_ENCRYPTION_KEY="<YOUR_SHARED_FERNET_KEY>"      # EXACT same value you will put on FastAPI
export JWT_SECRET_KEY="<YOUR_RANDOM_64_HEX>"
export AWS_REGION="us-east-1"
export S3_DOCUMENT_BUCKET="$S3_BUCKET"
```

> **Important for HITL approvals on AgentCore:** AgentCore's entrypoint gets `chat_id` from FastAPI in each invocation payload, and creates its own `telegram.Bot` from `TELEGRAM_BOT_TOKEN`. That token must be a **valid bot token for the chat** — i.e. the **same bot that received the user's message** (your dedicated AWS demo bot). Users must have started that bot and completed `/login` with their account first.

### 7.3 Create (or update) the AgentCore Runtime with a Python script

Why write a small Python script instead of a 20-line `aws` CLI JSON string?
- `CreateAgentRuntime` returns **202 `CREATING`** asynchronously — you must poll `GetAgentRuntime` until `READY` before invoking, or first test calls fail with `ResourceNotFoundException` / `ConflictException`.
- `environmentVariables` is a string-to-string map (max **50** keys, max **5000** characters per value). A script checks those limits and required keys before calling AWS.
- `create_agent_runtime` fails with `ConflictException` if `agentRuntimeName` already exists. This script is **idempotent**: it looks up an existing runtime by name and calls `update_agent_runtime` (passing **all** config fields explicitly so environment variables, lifecycle settings, network config, and artifact are not accidentally reset).

Create `deploy_agentcore.py` (repo root — **do not** put secret values in the file itself):

```python
# deploy_agentcore.py
"""Create or update an AgentCore Runtime from ECR image + current shell env vars.

Usage (with env vars exported in shell):
    python deploy_agentcore.py

Writes non-secret runtime identifiers to agentcore_runtime.json.
Never prints secret environment variable values.
"""
from __future__ import annotations

import json
import os
import sys
import time

import boto3

REGION = os.environ.get("AWS_REGION", "us-east-1")
RUNTIME_NAME = os.environ.get("AGENTCORE_RUNTIME_NAME", "telegram_ai_agent_demo")
EXEC_ROLE_ARN = os.environ.get("AGENTCORE_EXEC_ROLE_ARN", "")
IMAGE_URI = os.environ.get("AGENT_IMAGE_URI", "")

# Whitelist of Settings env var names that the agent container needs.
# Only non-empty values present in os.environ are passed.
ENV_KEYS = [
    "APP_ENV",
    "AWS_REGION",
    "TELEGRAM_BOT_TOKEN",
    "OPENAI_API_KEY",
    "DATABASE_URL",
    "DATABASE_SSL",
    "JWT_SECRET_KEY",
    "JWT_ALGORITHM",
    "ACCESS_TOKEN_EXPIRE_MINUTES",
    "REFRESH_TOKEN_EXPIRE_DAYS",
    "OAUTH_ENCRYPTION_KEY",
    "BACKEND_BASE_URL",
    "GOOGLE_CLIENT_ID",
    "GOOGLE_CLIENT_SECRET",
    "PINECONE_API_KEY",
    "PINECONE_INDEX_NAME",
    "EMBEDDING_MODEL",
    "TAVILY_API_KEY",
    "TAVILY_MAX_RESULTS",
    "TAVILY_RESEARCH_MODEL",
    "MODEL_NAME",
    "MODEL_TEMPERATURE",
    "MODEL_MAX_TOKENS",
    "MODEL_TIMEOUT",
    "GMAIL_MCP_URL",
    "CALENDAR_MCP_URL",
    "NOTION_MCP_URL",
    "S3_DOCUMENT_BUCKET",
]

REQUIRED_NONEMPTY = [
    "TELEGRAM_BOT_TOKEN",
    "OPENAI_API_KEY",
    "DATABASE_URL",
    "OAUTH_ENCRYPTION_KEY",
    "JWT_SECRET_KEY",
    "BACKEND_BASE_URL",
]


def main() -> None:
    if not EXEC_ROLE_ARN or not IMAGE_URI:
        sys.exit("Export AGENTCORE_EXEC_ROLE_ARN and AGENT_IMAGE_URI before running.")
    if not RUNTIME_NAME[0].isalpha() or not all(c.isalnum() or c == "_" for c in RUNTIME_NAME) or len(RUNTIME_NAME) > 48:
        sys.exit("Invalid RUNTIME_NAME: must match [a-zA-Z][a-zA-Z0-9_]{0,47} (letters, digits, underscores only).")

    env_map: dict[str, str] = {}
    for key in ENV_KEYS:
        val = os.environ.get(key)
        if val is not None and val != "":
            env_map[key] = str(val)
    env_map["AWS_REGION"] = REGION

    missing = [k for k in REQUIRED_NONEMPTY if not env_map.get(k)]
    if missing:
        sys.exit(f"Missing required environment variables (names only): {missing}")

    if len(env_map) > 50:
        sys.exit(f"Too many env vars ({len(env_map)} > 50 limit on CreateAgentRuntime).")
    for k, v in env_map.items():
        if len(v) > 5000:
            sys.exit(f"Env var {k} exceeds 5000-character value limit.")

    ctrl = boto3.client("bedrock-agentcore-control", region_name=REGION)

    kwargs = dict(
        agentRuntimeArtifact={"containerConfiguration": {"containerUri": IMAGE_URI}},
        roleArn=EXEC_ROLE_ARN,
        networkConfiguration={"networkMode": "PUBLIC"},
        protocolConfiguration={
            "serverProtocol": "HTTP",
            "port": 8080,
            "path": "/invocations",
        },
        lifecycleConfiguration={
            # Idle session cleanup: 600s (10 min) keeps sessions warm during a demo
            # without leaving them alive for the default 900s+ overnight.
            # Lower to 300 (5 min) for minimal idle cost between demo rehearsals.
            "idleRuntimeSessionTimeout": int(os.environ.get("AGENTCORE_IDLE_TIMEOUT", "600")),
            "maxLifetime": 28800,  # 8 hours max instance lifetime (AWS default)
        },
        environmentVariables=env_map,
        # authorizerConfiguration intentionally omitted -> defaults to AWS_IAM (SigV4)
    )

    # Find existing runtime by name (idempotent create-or-update)
    existing_id = None
    paginator = ctrl.get_paginator("list_agent_runtimes")
    for page in paginator.paginate():
        for r in page.get("agentRuntimes", []):
            if r.get("agentRuntimeName") == RUNTIME_NAME:
                existing_id = r.get("agentRuntimeId")
                break
        if existing_id:
            break

    if existing_id:
        print(f"Updating existing runtime {RUNTIME_NAME} ({existing_id}) with image {IMAGE_URI} ...")
        resp = ctrl.update_agent_runtime(agentRuntimeId=existing_id, **kwargs)
    else:
        print(f"Creating runtime {RUNTIME_NAME} with image {IMAGE_URI} ...")
        resp = ctrl.create_agent_runtime(
            agentRuntimeName=RUNTIME_NAME,
            tags={"project": "telegram-ai-demo"},
            **kwargs,
        )

    agent_runtime_id = resp["agentRuntimeId"]
    agent_runtime_arn = resp["agentRuntimeArn"]
    print("Requested. Status:", resp.get("status"), "| ARN:", agent_runtime_arn)

    deadline = time.monotonic() + 900  # up to 15 min for first image pull & provisioning
    last_status = None
    while time.monotonic() < deadline:
        info = ctrl.get_agent_runtime(agentRuntimeId=agent_runtime_id)
        status = info.get("status")
        if status != last_status:
            print(f"Status: {status}")
            last_status = status
        if status == "READY":
            break
        if status in ("CREATE_FAILED", "UPDATE_FAILED", "DELETE_FAILED"):
            print("Failure reason:", info.get("failureReason") or info.get("statusReasons"))
            sys.exit(1)
        time.sleep(10)
    else:
        sys.exit("Timed out waiting for runtime to become READY.")

    # Non-secret metadata file (safe to read/print; still don't commit if you prefer clean repo)
    with open("agentcore_runtime.json", "w") as f:
        json.dump(
            {
                "agentRuntimeId": agent_runtime_id,
                "agentRuntimeArn": agent_runtime_arn,
                "region": REGION,
                "imageUri": IMAGE_URI,
                "idleRuntimeSessionTimeout": kwargs["lifecycleConfiguration"]["idleRuntimeSessionTimeout"],
            },
            f,
            indent=2,
        )

    print("\nRuntime is READY.")
    print("Export this for FastAPI configuration:")
    print(f'export AGENT_RUNTIME_ARN="{agent_runtime_arn}"')


if __name__ == "__main__":
    main()
```

Run it (from repo root; `boto3` is already in your `.venv`):

```bash
.venv/bin/python deploy_agentcore.py
# Then in THIS shell (or copy from agentcore_runtime.json):
export AGENT_RUNTIME_ARN=$(python3 -c "import json; print(json.load(open('agentcore_runtime.json'))['agentRuntimeArn'])")
echo "$AGENT_RUNTIME_ARN"
```

What happens on `READY`:
- AgentCore pulls the image from ECR (using the execution role's ECR permissions), creates the default endpoint `DEFAULT` (because we did not specify a custom qualifier/endpoint name), and exposes `/invocations` + `/ping` on port `8080` internally to the AgentCore data plane.
- Inbound auth is `AWS_IAM` (SigV4). Only principals with `bedrock-agentcore:InvokeAgentRuntime` on this ARN can call it.

> **Security trade-off of `environmentVariables` (know it, choose it knowingly):**
> - Pros: zero extra code, zero Secrets Manager cost (`$0.40/secret/mo`), injected before Python starts so `Settings` sees them immediately.
> - Trade-off: `environmentVariables` values are returned by `bedrock-agentcore-control:GetAgentRuntime` to anyone with IAM permission `bedrock-agentcore:GetAgentRuntime` (and visible in CloudTrail request parameters on `CreateAgentRuntime` unless masked by CloudTrail data-event settings). Never give `GetAgentRuntime` to untrusted principals, and never attach the runtime's own admin permissions to FastAPI's task role. For a demo this is standard and acceptable; for stricter production secret hygiene use a Secrets Manager fetch at boot (Section 6.3.3 note about `lru_cache` import order) and grant only `secretsmanager:GetSecretValue` to the execution role.

### 7.4 Test the AgentCore Runtime directly (before touching FastAPI)

Always test in two steps: **`warmup` first** (no LLM cost, checks container startup, DB-independent path, and image readiness), then a **tiny LLM call** with `chat_id` **omitted/null**.

Why `chat_id: null` for tests? Because `agent.py:179` only creates/sends a Telegram approval card when `chat_id is not None`. Testing with synthetic `user_id=900001` and `chat_id=null` guarantees **no real Telegram user receives messages** from automated tests.

#### Test A — Free warmup invocation

```bash
SESSION_ID=$(python3 -c "import hashlib; print(hashlib.sha256(b'tg-agent-session:900001').hexdigest())")
echo "Session ID length: ${#SESSION_ID}"   # 64 chars (>= 33 required)

cat > /tmp/ac-warmup.json <<'EOF'
{"action": "warmup"}
EOF

aws bedrock-agentcore invoke-agent-runtime \
  --region "$AWS_REGION" \
  --agent-runtime-arn "$AGENT_RUNTIME_ARN" \
  --runtime-session-id "$SESSION_ID" \
  --content-type "application/json" \
  --accept "application/json" \
  --payload "fileb:///tmp/ac-warmup.json" \
  --cli-read-timeout 240 \
  /tmp/ac-warmup-out.json

cat /tmp/ac-warmup-out.json
echo ""
# Expected: {"response": "warm"}
```

Notes on the CLI flags (verified against AWS CLI v2 reference):
- `outfile` (`/tmp/ac-warmup-out.json` above) is a **required positional argument** — it receives the streaming response body.
- `--payload` is a binary blob field — use **`fileb://`** so it is sent as raw file bytes regardless of `--cli-binary-format`.
- `--cli-read-timeout 240` is **essential**: AWS CLI defaults `--cli-read-timeout` to **60 seconds**, and cold start or multi-tool LLM loops can exceed 60s (producing a local `ReadTimeout` even when the agent later finishes fine).

#### Test B — Real agent turn (OpenAI + DB reads)

```bash
cat > /tmp/ac-ping-llm.json <<'EOF'
{"messages": [["user", "Reply with exactly: AGENTCORE_OK"]], "user_id": 900001, "chat_id": null}
EOF

aws bedrock-agentcore invoke-agent-runtime \
  --region "$AWS_REGION" \
  --agent-runtime-arn "$AGENT_RUNTIME_ARN" \
  --runtime-session-id "$SESSION_ID" \
  --content-type "application/json" \
  --accept "application/json" \
  --payload "fileb:///tmp/ac-ping-llm.json" \
  --cli-read-timeout 240 \
  /tmp/ac-llm-out.json

cat /tmp/ac-llm-out.json
echo ""
```

If Test B succeeds, AgentCore can reach OpenAI and run your full `ask_agent` stack.

#### Troubleshooting errors during standalone tests

| Error you see | Meaning | What to check / fix |
|---|---|---|
| `AccessDeniedException` / HTTP `403` `ACCESS_DENIED` on invoke | Caller IAM lacks permission (or you passed `runtimeUserId`) | Your Mac IAM identity needs `bedrock-agentcore:InvokeAgentRuntime` on the runtime ARN (or `BedrockAgentCoreFullAccess`). Remove `--runtime-user-id` unless policy grants `InvokeAgentRuntimeForUser`. |
| Runtime stuck in `CREATE_FAILED` | Image pull failed or container never became healthy on `/ping` | Check execution role trust policy (`bedrock-agentcore.amazonaws.com` + `SourceAccount`/`SourceArn`), ECR permissions in `agentcore-exec-policy.json`, role attached to runtime, `docker buildx imagetools inspect` architecture is `linux/arm64`, and container listens on `0.0.0.0:8080`. |
| `RuntimeClientError` (HTTP `424`) | Your container returned non-2xx (400/500) from `/invocations` | Read CloudWatch logs for the runtime (`aws logs tail` below). Common causes: `ModuleNotFoundError` (missing dep in `requirements-agent.txt`, e.g. `pwdlib`/`httpx2`), DB connection timeout (using `localhost` `DATABASE_URL` on AgentCore — must use Neon public host!), `InvalidToken` (mismatched `OAUTH_ENCRYPTION_KEY` between FastAPI and AgentCore), missing `OPENAI_API_KEY`. |
| `ValidationException` on session ID | `runtimeSessionId` < 33 chars or bad characters | Always use a 64-char SHA-256 hex string like our wrapper generates. |
| `ConflictException` / HTTP `409` | Concurrent invokes on the same `runtimeSessionId` | Never send two test invocations with the same session ID simultaneously. FastAPI wrapper's per-session lock prevents this in production path. |
| `ServiceQuotaExceededException` / HTTP `402` | Runtime session or microVM quota reached | Check Service Quotas for Bedrock AgentCore in `AWS_REGION`; stop stale sessions (Section 7.5). |

### 7.5 Logs, lifecycle cleanup, and updating the runtime

**View CloudWatch Logs for AgentCore:**
AgentCore writes runtime/container logs under log groups starting with `/aws/bedrock-agentcore/runtimes`. List exact names rather than guessing:

```bash
aws logs describe-log-groups \
  --region "$AWS_REGION" \
  --log-group-name-prefix "/aws/bedrock-agentcore/runtimes" \
  --query 'logGroups[].logGroupName' \
  --output text

# Tail the log group that belongs to your runtime (replace name):
export AC_LOG_GROUP="<paste-log-group-name-from-above>"
aws logs tail "$AC_LOG_GROUP" --follow --region "$AWS_REGION"
```

Set a **7-day retention** on log groups so logs don't accumulate forever at `$0.50/GB` ingestion + storage charges:

```bash
for LG in $(aws logs describe-log-groups --region "$AWS_REGION" \
  --log-group-name-prefix "/aws/bedrock-agentcore/runtimes" \
  --query 'logGroups[].logGroupName' --output text); do
  aws logs put-retention-policy --region "$AWS_REGION" --log-group-name "$LG" --retention-in-days 7
done
```

**Stop a specific session immediately (instead of waiting `idleRuntimeSessionTimeout`):**
Useful after tests to release session memory right away. Caller needs `bedrock-agentcore:StopRuntimeSession` (included in `BedrockAgentCoreFullAccess` for your deployer identity — not granted to FastAPI's role by default):

```bash
aws bedrock-agentcore stop-runtime-session \
  --region "$AWS_REGION" \
  --agent-runtime-arn "$AGENT_RUNTIME_ARN" \
  --runtime-session-id "$SESSION_ID"
```

**Update code later (new image tag):**
Do not reuse `:v1` and expect warm sessions to restart automatically — running microVM sessions keep their already-loaded code, and image tags like `:latest` are mutable so AgentCore can't tell a new push from an old one. Use a **new tag** each deploy:

```bash
export AGENT_IMAGE_TAG="v2"
export AGENT_IMAGE_URI="${ECR_REGISTRY}/${AGENT_ECR_REPO}:${AGENT_IMAGE_TAG}"

docker buildx build --platform linux/arm64 -f Dockerfile.agentcore -t "$AGENT_IMAGE_URI" --push .

# Re-run deploy_agentcore.py (idempotently calls update_agent_runtime and waits for READY)
# Make sure the same env vars are still exported in your shell first!
.venv/bin/python deploy_agentcore.py
```

`update_agent_runtime` transitions status to `UPDATING` then `READY`. Note that **new** sessions get the new image/version; an existing idle microVM session may still be running old code until it terminates — after a code deploy before your demo, run `stop_runtime_session` on your test session or use a fresh session (our wrapper derives session ID deterministically per user, so stopping the user's session once forces a fresh microVM on their next message — important to know if you test with your own account, deploy a fix, and think your fix "didn't apply"!).

> **Tip on sticky sessions during active iteration:** Because our FastAPI wrapper computes `runtimeSessionId = sha256("tg-agent-session:{user_id}")`, each user maps to one sticky session ID. That is great for warm latency, but after an `update_agent_runtime` your own user session may still be pinned to the old microVM until its idle timeout. Stop that session via `stop_runtime_session` right after deploying a fix. (You can also append a deploy version env var to the salt in `_session_id_for_user` — e.g. include `os.environ.get("AGENT_SESSION_VERSION", "1")` in the hash input — so bumping `AGENT_SESSION_VERSION` on FastAPI automatically gives everyone brand-new sessions pointing at the new runtime version! Nice zero-AWS-call trick: add `"v1"` → `"v2"` in `tg-agent-session:{AGENT_SESSION_VERSION}:{user_id}`.)

### 7.6 Pre-demo warm-up strategy on AgentCore

Cold starts happen when there is no running session for a `runtimeSessionId`. With `idleRuntimeSessionTimeout=600` (10 minutes):
- Set `AGENTCORE_IDLE_TIMEOUT=600` (10 minutes) or `900` (15 minutes, default) **for demo day** so sessions stay warm between audience questions; keep `300` (5 min) for cost-minimal rehearsal days.
- **15 minutes before the live demo:**
  1. Make sure FastAPI is running and healthy.
  2. Warm up **your demo user's session** by running one real, cheap Telegram message to your AWS demo bot from your demo Telegram account (e.g., `"Hi, say ready in 3 words"`), or invoke AgentCore directly with that user's `user_id` + `chat_id: null` and a trivial prompt.
  3. For expected audience members (if you know their `user_id`s), you can pre-warm each `user_id`'s session with `{"messages": [["user", "Reply OK"]], "user_id": <id>, "chat_id": null}` via `invoke-agent-runtime` with **different** `runtimeSessionId` values matching `_session_id_for_user(user_id)` — or simply use a small warm-up script calling `invoke_agent_runtime` concurrently via `ThreadPoolExecutor(max_workers=5)` so all expected sessions are warm before you start presenting.
- Never rely on external HTTP uptime pings to keep AgentCore warm: external pings hit `/ping` (which does not run `ask_agent` and must not keep sessions busy), and nobody outside AWS can reach the container's port `8080` directly anyway — all traffic goes through `InvokeAgentRuntime`.

### 7.7 Optional alternative: `bedrock-agentcore-starter-toolkit` CLI

If you prefer the official CLI instead of `deploy_agentcore.py`:

```bash
python3 -m venv /tmp/ac-toolkit-venv
source /tmp/ac-toolkit-venv/bin/activate
pip install bedrock-agentcore-starter-toolkit
agentcore --help

agentcore configure \
  --entrypoint agent_runtime_entrypoint.py \
  --name telegram_ai_agent_demo \
  --execution-role "$AGENTCORE_EXEC_ROLE_ARN" \
  --deployment-type container \
  --requirements-file requirements-agent.txt \
  --ecr auto \
  --disable-otel \
  --disable-memory

agentcore launch
```

Caveats of the toolkit path vs `deploy_agentcore.py`:
- Toolkit defaults to `direct_code_deploy` if you omit `-dt container` — for `deployment-type container` it builds/pushes containers for you (or uses CodeBuild with `--code-build-execution-role`). Pass `-dt container` explicitly as above to keep our Dockerfile-based slim build.
- Toolkit writes `.bedrock_agentcore.yaml` locally and passes `--env` key-value flags for env vars (`agentcore configure --env KEY=VALUE ...` or `agentcore launch --env KEY=VALUE ...`); if you omit `--env` flags, your container won't get `OPENAI_API_KEY`/`DATABASE_URL`/etc. and will crash on startup. Passing 25 env vars through CLI flags is unwieldy and puts secrets into shell history — another reason `deploy_agentcore.py` (which reads `os.environ` cleanly without putting values on the command line) is recommended here.
- Starter toolkit also manages its own config/state and may configure CodeBuild/OTel roles unless disabled (`--disable-otel`, `--disable-memory`). The boto3 path gives exact control over IAM policy and env vars.

---

## 8. FastAPI on EC2 (Options A1 and C1)

Covers:
- **Option C1:** FastAPI on EC2 + agent on AgentCore Runtime (uses `AGENT_RUNTIME_ARN`, `Neon` public DB).
- **Option A1:** FastAPI + agent **both on EC2** (in-process `ask_agent`; can use Neon DB or local Docker Postgres — see Section 10 for Option A1 specifics).

What we deploy on EC2:
- One EC2 instance (`t4g.small` recommended: 2 vCPU Graviton ARM, 2 GiB RAM — ~$12.26/mo + IPv4; `t4g.micro` works with 2 GB swap — ~$6.13/mo + IPv4).
- **No ALB**, **no NAT Gateway**. Caddy container handles ports `80`/`443` and gets a free Let's Encrypt TLS certificate automatically.
- **Elastic IP** so the public IPv4 doesn't change on reboot (~$3.65/mo IPv4 charge).
- FastAPI container runs `uvicorn telegram_bot.main:app --host 0.0.0.0 --port 8000 --workers 1`.
- App container port `8000` is **not published to the internet** — only Caddy on `80`/`443` is public.

### 8.1 Prepare IAM instance profile and security group

If you haven't run Section 6.5 yet, run it now. If `AGENT_RUNTIME_ARN` is now known (Option C1), ensure `TgFastApiEc2Role` has `TgFastApiAppPolicy` attached (re-run the `render_json infra/iam/fastapi-app-policy.json` + `aws iam put-role-policy --policy-name TgFastApiAppPolicy` block from Section 6.5 with `AGENT_RUNTIME_ARN` exported).

Create the EC2 security group (SSH restricted to **your current IP only**, HTTP/HTTPS open to the world so Telegram can deliver webhooks and Let's Encrypt can validate):

```bash
export SG_NAME="tg-fastapi-ec2-sg"
export VPC_ID=$(aws ec2 describe-vpcs --filters "Name=isDefault,Values=true" --query 'Vpcs[0].VpcId' --output text --region "$AWS_REGION")

export SG_ID=$(aws ec2 create-security-group \
  --group-name "$SG_NAME" \
  --description "Security group for Telegram FastAPI on EC2 (HTTP/HTTPS public, SSH restricted)" \
  --vpc-id "$VPC_ID" \
  --region "$AWS_REGION" \
  --query 'GroupId' --output text)

export MY_IP=$(curl -s https://checkip.amazonaws.com | tr -d '[:space:]')
echo "Your public IP: $MY_IP"

aws ec2 authorize-security-group-ingress --group-id "$SG_ID" --region "$AWS_REGION" --protocol tcp --port 22 --cidr "${MY_IP}/32"
aws ec2 authorize-security-group-ingress --group-id "$SG_ID" --region "$AWS_REGION" --protocol tcp --port 80 --cidr 0.0.0.0/0
aws ec2 authorize-security-group-ingress --group-id "$SG_ID" --region "$AWS_REGION" --protocol tcp --port 443 --cidr 0.0.0.0/0
# Optional IPv6 HTTP/HTTPS for IPv6-only Telegram edge paths (Telegram supports IPv4 too; harmless to allow):
aws ec2 authorize-security-group-ingress --group-id "$SG_ID" --region "$AWS_REGION" --ip-permissions \
  "IpProtocol=tcp,FromPort=80,ToPort=80,Ipv6Ranges=[{CidrIpv6=::/0}]" \
  "IpProtocol=tcp,FromPort=443,ToPort=443,Ipv6Ranges=[{CidrIpv6=::/0}]" 2>/dev/null || true
```

Do **not** open port `8000` or `5432` in this security group.

### 8.2 Launch the EC2 instance (`t4g.small` ARM64 + Elastic IP)

Find the latest official Ubuntu 24.04 ARM64 AMI (Canonical account `099720109477`) and its root device name dynamically so you never use a stale or wrong-arch AMI:

```bash
export AMI_ID=$(aws ec2 describe-images \
  --owners 099720109477 \
  --region "$AWS_REGION" \
  --filters "Name=name,Values=ubuntu/images/*ubuntu-noble-24.04-arm64-server-*" "Name=state,Values=available" \
  --query 'sort_by(Images,&CreationDate)[-1].ImageId' \
  --output text)

export AMI_ROOT_DEV=$(aws ec2 describe-images --image-ids "$AMI_ID" --region "$AWS_REGION" --query 'Images[0].RootDeviceName' --output text)
echo "AMI=$AMI_ID root=$AMI_ROOT_DEV"

# SSH key pair (created once; keep .pem private)
aws ec2 create-key-pair --key-name tg-demo-key --region "$AWS_REGION" --query 'KeyMaterial' --output text > ~/.ssh/tg-demo-key.pem
chmod 400 ~/.ssh/tg-demo-key.pem

# Default public subnet in this VPC
export SUBNET_ID=$(aws ec2 describe-subnets --region "$AWS_REGION" \
  --filters "Name=vpc-id,Values=$VPC_ID" "Name=default-for-az,Values=true" \
  --query 'Subnets[0].SubnetId' --output text)

# Launch t4g.small (2 GB RAM) - or change to t4g.micro (1 GB + swap)
export INSTANCE_TYPE="t4g.small"
export INSTANCE_ID=$(aws ec2 run-instances \
  --image-id "$AMI_ID" \
  --instance-type "$INSTANCE_TYPE" \
  --key-name tg-demo-key \
  --security-group-ids "$SG_ID" \
  --subnet-id "$SUBNET_ID" \
  --iam-instance-profile Name="$EC2_INSTANCE_PROFILE" \
  --block-device-mappings "DeviceName=$AMI_ROOT_DEV,Ebs={VolumeSize=20,VolumeType=gp3,DeleteOnTermination=true}" \
  --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=tg-fastapi-demo},{Key=project,Value=telegram-ai-demo}]" \
  --region "$AWS_REGION" \
  --query 'Instances[0].InstanceId' --output text)

aws ec2 wait instance-running --instance-ids "$INSTANCE_ID" --region "$AWS_REGION"

# Elastic IP
export ALLOC_ID=$(aws ec2 allocate-address --domain vpc --region "$AWS_REGION" --query 'AllocationId' --output text)
export EIP=$(aws ec2 describe-addresses --allocation-ids "$ALLOC_ID" --region "$AWS_REGION" --query 'Addresses[0].PublicIp' --output text)
aws ec2 associate-address --instance-id "$INSTANCE_ID" --allocation-id "$ALLOC_ID" --region "$AWS_REGION"

echo "Instance running: $INSTANCE_ID  Elastic IP: $EIP"
```

### 8.3 Point DNS at your Elastic IP (needed for HTTPS / Let's Encrypt)

Telegram webhooks require a valid SSL certificate (`setWebhook` validates the certificate chain). Get a domain name pointing to `$EIP` **before** starting Caddy:

- **Own a domain?** Create an `A` record (e.g. `demo.yourdomain.com` → `<Elastic IP>`) in Route 53 or your DNS provider. TTL `60` seconds while setting up.
  - Using Route 53 hosted zone via CLI example:
    ```bash
    # export HOSTED_ZONE_ID="/hostedzone/XXXXXXXXXXXX"
    # export DOMAIN="demo.yourdomain.com"
    # aws route53 change-resource-record-sets --hosted-zone-id "$HOSTED_ZONE_ID" --change-batch "{\"Changes\":[{\"Action\":\"UPSERT\",\"ResourceRecordSet\":{\"Name\":\"$DOMAIN\",\"Type\":\"A\",\"TTL\":60,\"ResourceRecords\":[{\"Value\":\"$EIP\"}]}}]}"
    ```
- **No domain? Zero-cost demo options:**
  - **DuckDNS (free):** sign in at https://www.duckdns.org, create e.g. `yourname-tg-demo.duckdns.org`, set its IP to `<Elastic IP>`, and use `DOMAIN=yourname-tg-demo.duckdns.org` (and `BACKEND_BASE_URL=https://yourname-tg-demo.duckdns.org`). Let's Encrypt issues certificates for `*.duckdns.org` subdomains cleanly.
  - **Not recommended for production, fine for quick smoke test:** a temporary ngrok tunnel — you already use ngrok locally, so only use it in the cloud if you know what you're doing; a real domain + Caddy is much more stable.

Verify DNS propagation before starting containers:

```bash
export DOMAIN="demo.yourdomain.com"   # replace with your domain or your-sub.duckdns.org
dig +short "$DOMAIN"                  # or: nslookup "$DOMAIN"
# Must return exactly your Elastic IP ($EIP). If not, wait before starting Caddy.
```

### 8.4 Build and push the FastAPI Docker image

Create `requirements-fastapi.txt` at repo root. It omits `chromadb`, `faiss-cpu`, and `langchain-chroma` because **nothing under `src/telegram_bot` imports them** (verified by searching imports across the codebase) — dropping them cuts ~500 MB–1 GB of image bloat while keeping PDF/DOCX ingestion (`langchain-community` + `pypdf` + `docx2txt`) and all REST/Telegram/MCP features:

```text
# requirements-fastapi.txt
fastapi>=0.136.3
uvicorn>=0.49.0
pydantic-settings>=2.14.1
sqlalchemy>=2.0.50
asyncpg>=0.31.0
greenlet>=3.0.0
cryptography>=51.0.1
pyjwt>=2.14.0
pwdlib[argon2]>=0.3.1
python-telegram-bot>=22.8
httpx>=0.28.1
"langchain[mcp]>=1.4.0"
fastmcp>=4.2.0
langchain-openai>=1.3.2
langchain-text-splitters>=1.1.2
langchain-pinecone>=0.2.13
langchain-community>=0.4.2
pinecone>=7.3.0
tavily-python>=0.7.26
boto3>=1.45.10
pypdf>=6.13.2
docx2txt>=0.9
python-multipart>=0.0.32
aiosmtplib>=5.1.3
```

Create `Dockerfile.fastapi` at repo root:

```dockerfile
# Dockerfile.fastapi
FROM --platform=linux/arm64 python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src

WORKDIR /app

COPY requirements-fastapi.txt /app/requirements-fastapi.txt
RUN pip install --no-cache-dir -r /app/requirements-fastapi.txt

# Copy all Python package source (includes main.py, api/, services/, rag/, agents/, etc.)
COPY src/telegram_bot /app/src/telegram_bot

# Non-root runtime user
RUN useradd -m -u 10001 appuser && mkdir -p /app/uploads && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# 1 worker is REQUIRED: PTB Application + ConversationHandler state live in-process.
CMD ["uvicorn", "telegram_bot.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
```

Build and push to ECR (ARM64 so it runs natively on `t4g.small`/`t4g.micro`):

```bash
export API_IMAGE_TAG="v1"
export API_IMAGE_URI="${ECR_REGISTRY}/${API_ECR_REPO}:${API_IMAGE_TAG}"

docker buildx build \
  --platform linux/arm64 \
  -f Dockerfile.fastapi \
  -t "$API_IMAGE_URI" \
  --push \
  .
```

> **Why push from your Mac instead of building on `t4g.small`?** Docker image build installs many Python wheels and compiles/optimizes bytecode; doing that on a 2 GB `t4g.small` can take 10+ minutes or OOM on `pip` dependency resolution. Building on your Mac (Apple Silicon builds `arm64` natively in ~1–3 minutes) and pushing to ECR means EC2 just **pulls** the ready image in seconds. Also, this guarantees the image contains your **uncommitted local changes** (`main.py` router additions, HITL code, Section 4 wrapper files) because `docker build` uses your local working tree, not `git clone` of an older commit.

### 8.5 Configure the EC2 host (swap, Docker, env file, Caddy)

SSH into the instance (Ubuntu default user is `ubuntu`):

```bash
ssh -i ~/.ssh/tg-demo-key.pem -o StrictHostKeyChecking=accept-new ubuntu@"$EIP"
```

Run the following **on the EC2 instance**:

```bash
# 1. Add 2 GB swap (essential on t4g.micro 1 GB, helpful insurance on t4g.small 2 GB)
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-swappiness.conf
sudo sysctl --system >/dev/null

# 2. Install Docker + Compose plugin via official script
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
# Re-login (or run: newgrp docker) so group membership applies to your shell
exit
```

SSH back in and verify Docker:

```bash
ssh -i ~/.ssh/tg-demo-key.pem ubuntu@"$EIP"
docker version
docker compose version

# Install awscli on EC2 so we can log Docker in to ECR using the instance profile (no static keys!)
sudo apt-get update -y
sudo apt-get install -y awscli

# Export region for awscli/docker login (AWS_REGION env var name vs AWS_DEFAULT_REGION for AWS CLI v2:
# AWS CLI v2 recognizes AWS_DEFAULT_REGION reliably; export both.)
export AWS_REGION="us-east-1"
export AWS_DEFAULT_REGION="us-east-1"
export AWS_ACCOUNT_ID="<YOUR_AWS_ACCOUNT_ID>"
export ECR_REGISTRY="${AWS_ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
export API_ECR_REPO="tg-fastapi-app"
export API_IMAGE_URI="${ECR_REGISTRY}/${API_ECR_REPO}:v1"

aws sts get-caller-identity    # Must succeed and show TgFastApiEc2Role -> proves IAM instance profile works

aws ecr get-login-password --region "$AWS_REGION" | \
  docker login --username AWS --password-stdin "$ECR_REGISTRY"

# Persist region vars for docker compose / login on reboot (non-secret):
cat > ~/.aws_env <<EOF
export AWS_REGION=${AWS_REGION}
export AWS_DEFAULT_REGION=${AWS_REGION}
export API_IMAGE_URI=${API_IMAGE_URI}
EOF
echo '[ -f ~/.aws_env ] && source ~/.aws_env' >> ~/.bashrc
```

#### Create the FastAPI application environment file on the EC2 host

Create `/home/ubuntu/app/app.env` **on the server** (never copy your local `.env` into git or Docker image):

Run this **on EC2** (replace every `<...>` placeholder; `chmod 600` locks it to your user):

```bash
mkdir -p /home/ubuntu/app
cat > /home/ubuntu/app/app.env <<'EOF'
APP_ENV=production
AWS_REGION=us-east-1
AWS_DEFAULT_REGION=us-east-1

# Telegram (use your DEDICATED AWS demo bot token so local dev bot stays untouched!)
TELEGRAM_BOT_TOKEN=<DEMO_BOT_TOKEN>
WEBHOOK_BASE_URL=https://<YOUR_DOMAIN>
WEBHOOK_PATH=/telegram/webhook
TELEGRAM_WEBHOOK_SECRET=<RANDOM_64_HEX_WEBHOOK_SECRET>

# LLM & embeddings & Tavily (needed on FastAPI for document embeddings & in-process fallback)
OPENAI_API_KEY=<OPENAI_API_KEY>
MODEL_NAME=gpt-4o-mini
MODEL_TEMPERATURE=0.2
MODEL_MAX_TOKENS=1000
MODEL_TIMEOUT=30
EMBEDDING_MODEL=text-embedding-3-small
TAVILY_API_KEY=<TAVILY_API_KEY>
TAVILY_MAX_RESULTS=5

# PostgreSQL - PUBLIC SSL URL (Neon direct endpoint)
# Works for both Option C1 (shared with AgentCore) and Option A1/B.
DATABASE_URL=postgresql+asyncpg://<USER>:<PASSWORD>@<NEON_HOST>/<DBNAME>?sslmode=require
DATABASE_SSL=true

# Security / encryption (OAUTH_ENCRYPTION_KEY MUST match what you passed to AgentCore in Option C!)
JWT_SECRET_KEY=<RANDOM_64_HEX_JWT_SECRET>
JWT_ALGORITHM=HS256
OAUTH_ENCRYPTION_KEY=<SAME_FERNET_KEY_AS_AGENTCORE>

# Public backend URL (no trailing slash - validator strips trailing slashes anyway)
BACKEND_BASE_URL=https://<YOUR_DOMAIN>

# Admin account (override insecure defaults)
ADMIN_USERNAME=admin
ADMIN_PASSWORD=<STRONG_ADMIN_PASSWORD>

# Google OAuth (must match Google Cloud OAuth client credentials)
GOOGLE_CLIENT_ID=<GOOGLE_CLIENT_ID>
GOOGLE_CLIENT_SECRET=<GOOGLE_CLIENT_SECRET>

# Pinecone (dim 1536 cosine index)
PINECONE_API_KEY=<PINECONE_API_KEY>
PINECONE_INDEX_NAME=telegram-ai-agent

# S3 (boto3 uses EC2 instance role credentials automatically - do NOT set AWS_ACCESS_KEY_ID)
S3_DOCUMENT_BUCKET=<YOUR_S3_BUCKET_NAME>

# Split mode ONLY (Option C1): full AgentCore Runtime ARN.
# Leave EMPTY ("") for Option A1 (agent runs in-process inside this FastAPI container).
AGENTCORE_RUNTIME_ARN=<AGENT_RUNTIME_ARN_OR_EMPTY_STRING>
AGENTCORE_REGION=us-east-1
AGENTCORE_INVOKE_TIMEOUT=240
EOF

chmod 600 /home/ubuntu/app/app.env
```

> **Double-check on Option C1 vs Option A1 in `app.env`:**
> - **Option C1 (split):** `AGENTCORE_RUNTIME_ARN` = full `arn:aws:bedrock-agentcore:...` ARN; `DATABASE_URL` = Neon/Supabase URL reachable by AgentCore. AgentCore runtime's `environmentVariables` must have the **same `DATABASE_URL`, `OAUTH_ENCRYPTION_KEY`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `TELEGRAM_BOT_TOKEN`** and the **same `BACKEND_BASE_URL`**.
> - **Option A1 (in-process):** `AGENTCORE_RUNTIME_ARN=""` (empty!). Now `handlers.py` and `chat_service.py` call `ask_agent` directly inside FastAPI. Since agent runs on EC2, you *could* use local Docker Postgres — see Section 10 — but Neon free tier works for both and needs no volume backups.

#### Create `Caddyfile` and `docker-compose.prod.yml` on EC2

Run **on EC2** in `/home/ubuntu/app`:

```bash
cd /home/ubuntu/app

export DOMAIN="<YOUR_DOMAIN>"   # e.g. demo.yourdomain.com or your-sub.duckdns.org

cat > Caddyfile <<EOF
${DOMAIN} {
    encode zstd gzip

    reverse_proxy app:8000 {
        transport http {
            read_timeout 300s
            write_timeout 300s
        }
    }
}
EOF

cat > docker-compose.prod.yml <<'EOF'
services:
  app:
    image: ${API_IMAGE_URI}
    restart: unless-stopped
    env_file:
      - ./app.env
    expose:
      - "8000"
    depends_on: []
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5)"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 40s

  caddy:
    image: caddy:2-alpine
    restart: unless-stopped
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy_data:/data
      - caddy_config:/config
    depends_on:
      - app
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"

volumes:
  caddy_data:
  caddy_config:
EOF

# Make API_IMAGE_URI available to Docker Compose on EVERY run (Compose auto-reads ./.env for interpolation).
# Note: this ./.env on EC2 holds ONLY non-secret image URI / region config; all secrets stay in app.env (chmod 600).
source ~/.aws_env
cat > /home/ubuntu/app/.env <<EOF
API_IMAGE_URI=${API_IMAGE_URI}
AWS_REGION=${AWS_REGION}
AWS_DEFAULT_REGION=${AWS_REGION}
EOF
chmod 600 /home/ubuntu/app/.env

# Pull the prebuilt FastAPI image from ECR (using ~/.aws_env exported earlier)
aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "${API_IMAGE_URI%%/*}"

# Verify DNS already resolves to this instance's Elastic IP BEFORE starting Caddy:
curl -4 ifconfig.me; echo ""
dig +short "$DOMAIN" || getent hosts "$DOMAIN"

# Start containers
export API_IMAGE_URI
docker compose -f docker-compose.prod.yml up -d
```

Watch startup logs:

```bash
docker compose -f docker-compose.prod.yml logs -f app
```

You should see `Application startup complete (mode=webhook)` and `Setting Telegram webhook: https://<your-domain>/telegram/webhook` (`main.py:71–96`). Caddy will fetch a Let's Encrypt certificate within ~10–60 seconds (check `docker compose -f docker-compose.prod.yml logs caddy` for `certificate obtained successfully`).

### 8.6 Verify EC2 deployment

From your Mac (never use `setWebhook` against your live local bot — only check `getWebhookInfo` for the **dedicated demo bot** if you want to inspect):

```bash
# 1. Public HTTPS health check (should return {"status":"ok", ...} with valid TLS)
curl -sS "https://${DOMAIN}/health"
echo ""

# 2. Verify OpenAPI serves new routes (conversations, integrations, documents)
curl -sS "https://${DOMAIN}/openapi.json" | python3 -c "import sys,json; paths=json.load(sys.stdin)['paths']; print([p for p in sorted(paths) if any(k in p for k in ('conversations','integrations','documents'))])"

# 3. Verify Telegram webhook status on the DEDICATED DEMO BOT ONLY
# (Reads bot token from EC2 app.env over SSH without printing it to your local screen.)
ssh -i ~/.ssh/tg-demo-key.pem ubuntu@"$EIP" \
  'TOKEN=$(grep "^TELEGRAM_BOT_TOKEN=" /home/ubuntu/app/app.env | cut -d= -f2-); curl -s "https://api.telegram.org/bot${TOKEN}/getWebhookInfo"' \
  | python3 -c "import sys,json; d=json.load(sys.stdin); r=d.get('result',{}); print({'url': r.get('url'), 'pending_update_count': r.get('pending_update_count'), 'last_error_message': r.get('last_error_message')})"
```

If `getWebhookInfo` shows your `https://<domain>/telegram/webhook` URL, `last_error_message` is empty/absent, and `pending_update_count` goes down after sending a test message, Telegram delivery is working.

**Updating FastAPI on EC2 after code changes:**
From your Mac:
```bash
export API_IMAGE_TAG="v2"
export API_IMAGE_URI="${ECR_REGISTRY}/${API_ECR_REPO}:${API_IMAGE_TAG}"
docker buildx build --platform linux/arm64 -f Dockerfile.fastapi -t "$API_IMAGE_URI" --push .
```
Then on EC2 (`/home/ubuntu/.aws_env` sets `AWS_REGION`; project `.env` holds only `API_IMAGE_URI` for Compose):
```bash
cd /home/ubuntu/app
python3 - <<'PY'
import re
p = "/home/ubuntu/app/.env"
s = open(p).read()
s = re.sub(r"API_IMAGE_URI=.*", lambda m: m.group(0).rsplit(":", 1)[0] + ":v2", s)
open(p, "w").write(s)
print([l for l in s.splitlines() if l.startswith("API_IMAGE_URI=")][0])
PY

source ~/.aws_env
aws ecr get-login-password --region "$AWS_REGION" | docker login --username AWS --password-stdin "${AWS_ACCOUNT_ID:-$(aws sts get-caller-identity --query Account --output text)}.dkr.ecr.${AWS_REGION}.amazonaws.com"
docker compose -f docker-compose.prod.yml pull app
docker compose -f docker-compose.prod.yml up -d app
```
Note: restarting `app` re-runs `lifespan` (idempotent `create_tables` + `set_webhook` with `drop_pending_updates=False` so no pending messages are dropped). If you redeploy the app later, also remember AgentCore session pinning (Section 7.5): changes to `agent_runtime_client.py` run in FastAPI's new container immediately, whereas `ask_agent` code changes run inside AgentCore's image.

---

## 9. FastAPI on ECS Fargate (Options B and C2)

Covers:
- **Option C2:** FastAPI on ECS Fargate + agent on AgentCore Runtime (`AGENT_RUNTIME_ARN` set; agent invocations go over SigV4 `InvokeAgentRuntime`).
- **Option B (in-process):** FastAPI + `ask_agent` both inside the Fargate task (`AGENT_RUNTIME_ARN` empty/unset). All task/ALB/IAM steps are the same; only the task role policy (S3 only, no `InvokeAgentRuntime`) and `environment`/`secrets` differ (explained inline).

What we deploy on ECS Fargate:
- ECS cluster `tg-demo-cluster` running **Fargate** tasks with `desiredCount=1` (one task — PTB `Application` + `ConversationHandler` state live in-process).
- Fargate `runtimePlatform` **ARM64** (`cpuArchitecture: "ARM64"`, ~20% cheaper than x86 Fargate) using the ARM64 image `Dockerfile.fastapi` built in Section 8.4.
- Single container (`app`) on port `8000`, 1 uvicorn worker.
- **No NAT Gateway.** Tasks run in **public subnets** with `assignPublicIp=ENABLED` so they can reach ECR, CloudWatch Logs, OpenAI, Telegram, Tavily, Pinecone, Neon Postgres, and (Option C2) the AgentCore data-plane endpoint — without paying ~$33+/mo for a NAT Gateway. Their security group blocks inbound from the internet except what is strictly needed:
  - Behind an ALB: task SG allows port `8000` **only from the ALB's security group**.
  - Behind a Caddy sidecar (no ALB): task SG allows ports `80` and `443` from the internet; port `8000` is **not** open in the SG.

### 9.1 Create ECS IAM roles and CloudWatch log group

We create two roles, keeping the distinction straight:
1. `TgEcsTaskExecutionRole` — used by the **ECS service agent itself** before your code starts (pull images from ECR, create/write CloudWatch log streams, fetch SSM `secrets` values and inject them as container env vars).
2. `TgFastApiTaskRole` — assumed by **your running FastAPI code** at runtime (S3 document access, plus `bedrock-agentcore:InvokeAgentRuntime` in Option C2). FastAPI's `boto3` S3 client and AgentCore client pick up task-role credentials automatically via ECS container credential provider — never put `AWS_ACCESS_KEY_ID` in `app.env` or ECS secrets.

Run from your Mac terminal (with `AWS_REGION`, `AWS_ACCOUNT_ID`, `API_ECR_REPO`, `S3_BUCKET`, `AGENT_RUNTIME_ARN` exported — for Option B leave `AGENT_RUNTIME_ARN=""`):

```bash
mkdir -p infra/ecs
export CLUSTER_NAME="tg-demo-cluster"
export LOG_GROUP="/ecs/tg-fastapi"
export EXEC_ROLE_ECS="TgEcsTaskExecutionRole"
export TASK_ROLE_ECS="TgFastApiTaskRole"

cat > /tmp/ecs-tasks-trust.json <<'EOF'
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": { "Service": "ecs-tasks.amazonaws.com" },
      "Action": "sts:AssumeRole"
    }
  ]
}
EOF

# --- 1. Task Execution Role ---
aws iam create-role \
  --role-name "$EXEC_ROLE_ECS" \
  --assume-role-policy-document file:///tmp/ecs-tasks-trust.json \
  --tags Key=project,Value=telegram-ai-demo 2>/dev/null || echo "Execution role exists"

aws iam attach-role-policy \
  --role-name "$EXEC_ROLE_ECS" \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy

# Allow execution role to read SSM SecureString parameters under /tg-demo/* (ECS 'secrets').
# SSM Parameter Store Standard tier costs $0/month (no Secrets Manager $0.40/secret fee).
cat > /tmp/ecs-exec-ssm.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadSsmParametersForContainerSecrets",
      "Effect": "Allow",
      "Action": ["ssm:GetParameters", "ssm:GetParameter"],
      "Resource": "arn:aws:ssm:${AWS_REGION}:${AWS_ACCOUNT_ID}:parameter/tg-demo/*"
    }
  ]
}
EOF
aws iam put-role-policy \
  --role-name "$EXEC_ROLE_ECS" \
  --policy-name TgEcsExecutionSsmSecrets \
  --policy-document file:///tmp/ecs-exec-ssm.json

# Note: SSM SecureString with the default AWS-managed key (alias/aws/ssm) works with
# ssm:GetParameters alone. Only if you choose a CUSTOMER-MANAGED KMS key would you
# also add "kms:Decrypt" (scoped to that KMS key ARN) on TgEcsTaskExecutionRole.

# --- 2. Task Role (application permissions) ---
aws iam create-role \
  --role-name "$TASK_ROLE_ECS" \
  --assume-role-policy-document file:///tmp/ecs-tasks-trust.json \
  --tags Key=project,Value=telegram-ai-demo 2>/dev/null || echo "Task role exists"

if [ -n "$AGENT_RUNTIME_ARN" ]; then
  render_json infra/iam/fastapi-app-policy.json /tmp/task-app-policy.json
  aws iam put-role-policy \
    --role-name "$TASK_ROLE_ECS" \
    --policy-name TgFastApiAppPolicy \
    --policy-document file:///tmp/task-app-policy.json
  echo "Attached S3 + InvokeAgentRuntime policy to task role (Option C2)."
else
  cat > /tmp/task-s3-only.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "S3DocumentObjectAccess",
      "Effect": "Allow",
      "Action": ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::${S3_BUCKET}/users/*"
    },
    {
      "Sid": "S3ListBucket",
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": "arn:aws:s3:::${S3_BUCKET}"
    }
  ]
}
EOF
  aws iam put-role-policy \
    --role-name "$TASK_ROLE_ECS" \
    --policy-name TgFastApiS3Only \
    --policy-document file:///tmp/task-s3-only.json
  echo "Attached S3-only policy to task role (Option B / in-process)."
fi

# --- 3. ECS cluster + CloudWatch log group with 7-day retention ---
aws ecs create-cluster \
  --cluster-name "$CLUSTER_NAME" \
  --region "$AWS_REGION" \
  --tags key=project,value=telegram-ai-demo >/dev/null

aws logs create-log-group --log-group-name "$LOG_GROUP" --region "$AWS_REGION" 2>/dev/null || true
aws logs put-retention-policy --log-group-name "$LOG_GROUP" --retention-in-days 7 --region "$AWS_REGION"

export TASK_ROLE_ARN="$(aws iam get-role --role-name "$TASK_ROLE_ECS" --query 'Role.Arn' --output text)"
export EXECUTION_ROLE_ARN="$(aws iam get-role --role-name "$EXEC_ROLE_ECS" --query 'Role.Arn' --output text)"
rm -f /tmp/ecs-tasks-trust.json /tmp/ecs-exec-ssm.json /tmp/task-app-policy.json /tmp/task-s3-only.json
echo "Task role ARN: $TASK_ROLE_ARN"
echo "Execution role ARN: $EXECUTION_ROLE_ARN"
sleep 10
```

> **First-time service-linked roles (`iam:CreateServiceLinkedRole`):** The very first time an account creates an Application Load Balancer or ECS service, AWS creates service-linked roles (`AWSServiceRoleForElasticLoadBalancing`, `AWSServiceRoleForECS`). If your deployer IAM user gets `AccessDenied` mentioning `iam:CreateServiceLinkedRole`, either run the creation once with an admin identity or add a statement allowing `iam:CreateServiceLinkedRole` on `"Resource": "*"` with `"Condition": {"StringEquals": {"iam:AWSServiceName": ["elasticloadbalancing.amazonaws.com", "ecs.amazonaws.com"]}}`.

### 9.2 Store secrets in free SSM Parameter Store (not plaintext task definitions)

Putting secrets directly in ECS task definition `environment` saves them **in plaintext inside every task definition revision**, where anyone with `ecs:DescribeTaskDefinition` (and CloudTrail history) can read them — and old revisions keep old secrets forever. ECS `secrets` referencing **SSM Parameter Store `SecureString` Standard tier** costs **$0/month** (vs `$0.40/secret/month` = ~$4–5/month for Secrets Manager) and keeps values out of task definition JSON.

Two types of config on ECS:
- **`environment`** (plain `KEY=VALUE` in task definition): non-sensitive settings — `APP_ENV`, `AWS_REGION`, `WEBHOOK_BASE_URL`, `WEBHOOK_PATH`, `BACKEND_BASE_URL`, `MODEL_NAME`, `EMBEDDING_MODEL`, `PINECONE_INDEX_NAME`, `S3_DOCUMENT_BUCKET`, `JWT_ALGORITHM`, `TAVILY_MAX_RESULTS`, `MODEL_TIMEOUT`, `MODEL_MAX_TOKENS`, `MODEL_TEMPERATURE`, `DATABASE_SSL`, `AGENTCORE_REGION`, `AGENTCORE_INVOKE_TIMEOUT` (Option C2), and `AGENTCORE_RUNTIME_ARN` (ARN is non-secret; set `""` or omit for Option B).
- **`secrets`** (from SSM `/tg-demo/KEY`): `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `OPENAI_API_KEY`, `DATABASE_URL` (contains DB password), `JWT_SECRET_KEY`, `OAUTH_ENCRYPTION_KEY`, `ADMIN_PASSWORD`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `PINECONE_API_KEY`, `TAVILY_API_KEY`.

#### Step 1 — Create a local secrets file for this AWS deployment

Create `/tmp/tg-ecs-secrets.env` on your Mac (outside the repo so git never sees it). **Do not copy `localhost` `DATABASE_URL` from your local dev machine** — use your Neon/Supabase public SSL URL, and the **dedicated AWS demo bot token**:

```bash
cat > /tmp/tg-ecs-secrets.env <<'EOF'
TELEGRAM_BOT_TOKEN=<DEDICATED_AWS_DEMO_BOT_TOKEN>
TELEGRAM_WEBHOOK_SECRET=<RANDOM_64_HEX_WEBHOOK_SECRET>
OPENAI_API_KEY=<OPENAI_API_KEY>
DATABASE_URL=postgresql+asyncpg://<USER>:<PASSWORD>@<NEON_HOST>/<DBNAME>?sslmode=require
JWT_SECRET_KEY=<RANDOM_64_HEX_JWT_SECRET>
OAUTH_ENCRYPTION_KEY=<SAME_FERNET_KEY_AS_AGENTCORE_IN_OPTION_C>
ADMIN_PASSWORD=<STRONG_ADMIN_PASSWORD>
GOOGLE_CLIENT_ID=<GOOGLE_CLIENT_ID>
GOOGLE_CLIENT_SECRET=<GOOGLE_CLIENT_SECRET>
PINECONE_API_KEY=<PINECONE_API_KEY>
TAVILY_API_KEY=<TAVILY_API_KEY>
EOF
chmod 600 /tmp/tg-ecs-secrets.env
```

> Reminder: in Option C2, `OAUTH_ENCRYPTION_KEY`, `DATABASE_URL`, `TELEGRAM_BOT_TOKEN`, `GOOGLE_CLIENT_ID`, and `GOOGLE_CLIENT_SECRET` **must match** what you deployed to AgentCore in Section 7.2/7.3. If you sourced `src/telegram_bot/.env` earlier when running `deploy_agentcore.py`, `OAUTH_ENCRYPTION_KEY` here must be the exact same string.

#### Step 2 — Upload secrets to SSM and generate `secrets` references

Uses your `.venv/bin/python` (`boto3` already installed). Values are sent via the SDK (never placed on command-line args or printed):

```bash
.venv/bin/python - <<'PY'
import json, os, boto3

region = os.environ["AWS_REGION"]
acct = os.environ["AWS_ACCOUNT_ID"]
ssm = boto3.client("ssm", region_name=region)

refs = []
for line in open("/tmp/tg-ecs-secrets.env"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    v = v.strip().strip('"').strip("'")
    if not v or "<" in v and ">" in v:
        raise SystemExit(f"Placeholder still unfilled for {k} (fill all values before uploading).")
    if len(v.encode("utf-8")) > 4096:
        raise SystemExit(f"{k} exceeds SSM Standard 4 KB value limit.")
    name = f"/tg-demo/{k}"
    ssm.put_parameter(Name=name, Value=v, Type="SecureString", Tier="Standard", Overwrite=True)
    refs.append({
        "name": k,
        "valueFrom": f"arn:aws:ssm:{region}:{acct}:parameter{name}",
    })

with open("/tmp/ecs-secrets-refs.json", "w") as f:
    json.dump(refs, f, indent=2)
print(f"Uploaded {len(refs)} SecureString parameters under /tg-demo/ and wrote /tmp/ecs-secrets-refs.json (ARNs only).")
PY
```

Note: `AGENTCORE_RUNTIME_ARN` is passed as a plain non-secret `environment` entry in the task definition builder below (so you can switch it quickly between remote AgentCore and `""` in-process fallback without touching SSM). Make sure `TELEGRAM_WEBHOOK_SECRET` is non-empty (we generate it and put it in `/tg-demo/TELEGRAM_WEBHOOK_SECRET` above — FastAPI's `set_webhook` and webhook verifier both read it from `Settings`).

### 9.3 Choose ingress: ALB + ACM vs no-ALB Caddy sidecar

Both patterns run in **public subnets with `assignPublicIp=ENABLED`** (no NAT Gateway needed). Choose one:

| Ingress pattern | Fixed monthly cost (approx., us-east-1) | Stable URL across task replacements? | ACM / domain requirement | Best for |
|---|---|---|---|---|
| **Pattern 1: ALB + ACM + HTTPS** (recommended on ECS) | **~$25–28/mo** extra on top of Fargate task + task public IPv4: ALB base `$0.0225/h` (~$16.43/mo) + **2 ALB public IPv4s** (~$7.30/mo) + LCU (~$1.5–4/mo). ACM cert itself is **free** (public cert for your domain). | **Yes** — ALB DNS name never changes | Requires **a domain you control DNS records for** (to add ACM DNS validation CNAME). Free public ACM cert. | Cleanest Fargate production-style demo; rolling updates & health checks built in |
| **Pattern 2: Caddy sidecar (no ALB)** | **~$0** ingress overhead — uses the **single task public IPv4** you already pay for (**~$3.65/mo**). Total Fargate+IPv4 ≈ **$18/mo** at `0.5 vCPU/1 GB` ARM. | **No** — task replacement gets a new public IP (you must update the DNS A record) | Needs domain or **free DuckDNS subdomain** pointing A record to task public IP. Caddy gets Let's Encrypt cert via HTTP-01 automatically — **works with DuckDNS** (no ACM CNAME validation needed). | Minimum-budget ECS demo |

> **Why not put Fargate tasks in private subnets?** Private subnets have no route to the internet unless you attach a **NAT Gateway** (~$33/mo fixed + $0.045/GB + NAT's Elastic IP IPv4 charge). With `assignPublicIp=ENABLED` in public subnets and a tight security group (only ALB SG → `8000`, or public `80`/`443` to Caddy), tasks get full outbound internet and safe inbound HTTPS at zero NAT cost.

#### Get two public subnets in different Availability Zones (used by both patterns)

ALBs **require subnets in at least two Availability Zones**. Default VPCs have one default public subnet per AZ. Pick two in distinct AZs:

```bash
VPC_ID=$(aws ec2 describe-vpcs --filters "Name=isDefault,Values=true" --query 'Vpcs[0].VpcId' --output text --region "$AWS_REGION")
export SUBNET_IDS=$(.venv/bin/python - <<PY
import boto3
ec2 = boto3.client("ec2", region_name="$AWS_REGION")
subs = ec2.describe_subnets(Filters=[
    {"Name": "vpc-id", "Values": ["$VPC_ID"]},
    {"Name": "default-for-az", "Values": ["true"]},
])["Subnets"]
by_az = {}
for s in sorted(subs, key=lambda x: x["AvailabilityZone"]):
    by_az.setdefault(s["AvailabilityZone"], s["SubnetId"])
picked = list(by_az.values())[:2]
assert len(picked) >= 2, "Need default subnets in >=2 AZs"
print(",".join(picked))
PY
)
echo "Public subnets (2 AZs): $SUBNET_IDS"
```

If your account has no default VPC, create subnets in public VPC subnets and ensure their route table has `0.0.0.0/0 → igw-...` (Internet Gateway) so `assignPublicIp=ENABLED` gives actual internet connectivity.

---

### 9.4 Pattern 1 — Deploy ECS Fargate behind ALB + ACM (no NAT Gateway)

#### Step A — Create ALB security group and target group security group rules

```bash
export ALB_SG_NAME="tg-alb-sg"
export TASK_SG_NAME="tg-ecs-task-sg"

export ALB_SG_ID=$(aws ec2 create-security-group \
  --group-name "$ALB_SG_NAME" --description "Public ALB HTTPS/HTTP ingress for Telegram demo" \
  --vpc-id "$VPC_ID" --region "$AWS_REGION" --query 'GroupId' --output text 2>/dev/null || \
  aws ec2 describe-security-groups --filters "Name=group-name,Values=$ALB_SG_NAME" "Name=vpc-id,Values=$VPC_ID" --query 'SecurityGroups[0].GroupId' --output text --region "$AWS_REGION")

export TASK_SG_ID=$(aws ec2 create-security-group \
  --group-name "$TASK_SG_NAME" --description "Fargate task SG (app port 8000 from ALB SG only)" \
  --vpc-id "$VPC_ID" --region "$AWS_REGION" --query 'GroupId' --output text 2>/dev/null || \
  aws ec2 describe-security-groups --filters "Name=group-name,Values=$TASK_SG_NAME" "Name=vpc-id,Values=$VPC_ID" --query 'SecurityGroups[0].GroupId' --output text --region "$AWS_REGION")

# ALB open on 80 (HTTP -> HTTPS redirect) and 443 (HTTPS) to the internet
aws ec2 authorize-security-group-ingress --group-id "$ALB_SG_ID" --region "$AWS_REGION" --protocol tcp --port 80 --cidr 0.0.0.0/0 2>/dev/null || true
aws ec2 authorize-security-group-ingress --group-id "$ALB_SG_ID" --region "$AWS_REGION" --protocol tcp --port 443 --cidr 0.0.0.0/0 2>/dev/null || true

# Task allows port 8000 ONLY from ALB security group (even though task has public IP, internet cannot reach :8000)
aws ec2 authorize-security-group-ingress --group-id "$TASK_SG_ID" --region "$AWS_REGION" --protocol tcp --port 8000 --source-group "$ALB_SG_ID" 2>/dev/null || true

echo "ALB_SG_ID=$ALB_SG_ID  TASK_SG_ID=$TASK_SG_ID"
```

#### Step B — Request a free ACM certificate and validate DNS

Run this **only if you own/manage DNS for `DOMAIN`** (e.g., `demo.yourdomain.com`). **You cannot validate an ACM certificate for a DuckDNS subdomain via ACM's CNAME record** (DuckDNS free accounts don't let you create arbitrary sub-subdomain CNAMEs like `_abc.foo.duckdns.org`) — if using a DuckDNS subdomain, use **Pattern 2 (Caddy sidecar)** instead.

```bash
export DOMAIN="demo.yourdomain.com"   # replace with your domain
export CERT_ARN=$(aws acm request-certificate \
  --domain-name "$DOMAIN" \
  --validation-method DNS \
  --region "$AWS_REGION" \
  --tags Key=project,Value=telegram-ai-demo \
  --query 'CertificateArn' --output text)

aws acm describe-certificate --certificate-arn "$CERT_ARN" --region "$AWS_REGION" \
  --query 'Certificate.DomainValidationOptions[0].ResourceRecord'
```

Add the printed `CNAME` `Name` and `Value` to your DNS provider (in Route 53 you can click *Create records in Route 53* in the ACM console; externally, add the CNAME exactly — note many DNS providers auto-append your root domain to `Name`). Check status until `ISSUED`:

```bash
aws acm describe-certificate --certificate-arn "$CERT_ARN" --region "$AWS_REGION" \
  --query 'Certificate.Status' --output text   # wait until ISSUED (usually 2-15 min)
```

#### Step C — Create ALB, target group, and listeners

```bash
export ALB_NAME="tg-demo-alb"
export TG_NAME="tg-fastapi-tg"

# Convert comma-separated SUBNET_IDS to space-separated list for CLI
SUBNET_LIST=$(echo "$SUBNET_IDS" | tr ',' ' ')

export ALB_ARN=$(aws elbv2 create-load-balancer \
  --name "$ALB_NAME" \
  --subnets $SUBNET_LIST \
  --security-groups "$ALB_SG_ID" \
  --scheme internet-facing \
  --type application \
  --ip-address-type ipv4 \
  --tags Key=project,Value=telegram-ai-demo \
  --region "$AWS_REGION" \
  --query 'LoadBalancers[0].LoadBalancerArn' --output text)

export TG_ARN=$(aws elbv2 create-target-group \
  --name "$TG_NAME" \
  --protocol HTTP \
  --port 8000 \
  --vpc-id "$VPC_ID" \
  --target-type ip \
  --health-check-protocol HTTP \
  --health-check-path /health \
  --health-check-interval-seconds 30 \
  --healthy-threshold-count 2 \
  --unhealthy-threshold-count 3 \
  --matcher HttpCode=200 \
  --tags Key=project,Value=telegram-ai-demo \
  --region "$AWS_REGION" \
  --query 'TargetGroups[0].TargetGroupArn' --output text)

# Faster drain on deploy (default 300s makes old tasks linger during container deregistration)
aws elbv2 modify-target-group-attributes \
  --target-group-arn "$TG_ARN" \
  --attributes Key=deregistration_delay.timeout_seconds,Value=30 Key=stickiness.enabled,Value=false \
  --region "$AWS_REGION"

# Raise ALB idle timeout to 180s so synchronous REST chat (if you demo via REST) isn't cut at 60s.
# Telegram webhooks return immediately anyway so webhooks are unaffected either way.
aws elbv2 modify-load-balancer-attributes \
  --load-balancer-arn "$ALB_ARN" \
  --attributes Key=idle_timeout.timeout_seconds,Value=180 \
  --region "$AWS_REGION"

# HTTPS:443 listener forwarding to target group
aws elbv2 create-listener \
  --load-balancer-arn "$ALB_ARN" \
  --protocol HTTPS --port 443 \
  --certificates CertificateArn="$CERT_ARN" \
  --default-actions Type=forward,TargetGroupArn="$TG_ARN" \
  --ssl-policy ELBSecurityPolicy-TLS13-1-2-2021-06 \
  --region "$AWS_REGION" >/dev/null

# HTTP:80 listener -> 301 redirect to HTTPS:443
aws elbv2 create-listener \
  --load-balancer-arn "$ALB_ARN" \
  --protocol HTTP --port 80 \
  --default-actions Type=redirect,RedirectConfig='{Protocol=HTTPS,Port="443",StatusCode=HTTP_301}' \
  --region "$AWS_REGION" >/dev/null

export ALB_DNS=$(aws elbv2 describe-load-balancers --load-balancer-arns "$ALB_ARN" --region "$AWS_REGION" --query 'LoadBalancers[0].DNSName' --output text)
export ALB_ZONE_ID=$(aws elbv2 describe-load-balancers --load-balancer-arns "$ALB_ARN" --region "$AWS_REGION" --query 'LoadBalancers[0].CanonicalHostedZoneId' --output text)
echo "ALB DNS: $ALB_DNS"
```

> **SSL policy note:** `ELBSecurityPolicy-TLS13-1-2-2021-06` is offered in current regions. If your region rejects that policy name, omit `--ssl-policy` to use the default secure policy.

#### Step D — Point `DOMAIN` at the ALB

- **Route 53 hosted zone:** create an **Alias** record type `A` (and `AAAA` optional) for `demo.yourdomain.com` → target "Alias to Application and Classic Load Balancer" → select `tg-demo-alb` (or via CLI using `--change-batch` with `AliasTarget` `HostedZoneId=$ALB_ZONE_ID`, `DNSName=$ALB_DNS`, `EvaluateTargetHealth=true`).
  - Note: Route 53 charges **$0.50/month per hosted zone** (plus $0.40/M queries) — if your domain already lives at Cloudflare/GoDaddy/etc. and you don't want a Route 53 zone, use your existing DNS provider below for free.
- **External DNS (Cloudflare, Namecheap, GoDaddy, etc.):** create a `CNAME` record for `demo` → `<ALB_DNS>` (e.g. `tg-demo-alb-123456789.us-east-1.elb.amazonaws.com`), **DNS only / grey cloud** if using Cloudflare (avoid Cloudflare proxy SSL-mode mismatch on port 443 during initial setup — if you do enable Cloudflare proxy later, set SSL mode to Full (strict)).
- Verify `dig +short "$DOMAIN"` resolves to ALB IPs before starting tasks if you want immediate health-check readiness (ACM cert must be `ISSUED` — already ensured in Step B).

#### Step E — Register task definition and create ECS service

First, pick `WEBHOOK_BASE_URL` = `https://$DOMAIN` and `BACKEND_BASE_URL` = `https://$DOMAIN`. Export them plus `S3_DOCUMENT_BUCKET` and `AGENT_RUNTIME_ARN` (`""` for Option B), then run this builder script from your Mac (repo root):

```bash
# Make sure API_IMAGE_URI, task role ARNs, and image build/push (Section 8.4) are ready:
export API_IMAGE_URI="${API_IMAGE_URI:-${ECR_REGISTRY}/${API_ECR_REPO}:v1}"
export TASK_ROLE_ARN="${TASK_ROLE_ARN:-$(aws iam get-role --role-name "$TASK_ROLE_ECS" --region "$AWS_REGION" --query 'Role.Arn' --output text)}"
export EXECUTION_ROLE_ARN="${EXECUTION_ROLE_ARN:-$(aws iam get-role --role-name "$EXEC_ROLE_ECS" --region "$AWS_REGION" --query 'Role.Arn' --output text)}"

export WEBHOOK_BASE_URL="https://${DOMAIN}"
export BACKEND_BASE_URL="https://${DOMAIN}"
export S3_DOCUMENT_BUCKET="$S3_BUCKET"
export AGENT_RUNTIME_ARN="${AGENT_RUNTIME_ARN:-}"   # empty for Option B in-process

.venv/bin/python - <<'PY'
import json, os

region = os.environ["AWS_REGION"]
secrets = json.load(open("/tmp/ecs-secrets-refs.json"))

env_map = {
    "APP_ENV": "production",
    "AWS_REGION": region,
    "WEBHOOK_BASE_URL": os.environ["WEBHOOK_BASE_URL"],
    "WEBHOOK_PATH": "/telegram/webhook",
    "BACKEND_BASE_URL": os.environ["BACKEND_BASE_URL"],
    "DATABASE_SSL": "true",
    "JWT_ALGORITHM": "HS256",
    "MODEL_NAME": os.environ.get("MODEL_NAME", "gpt-4o-mini"),
    "EMBEDDING_MODEL": "text-embedding-3-small",
    "MODEL_TIMEOUT": os.environ.get("MODEL_TIMEOUT", "30"),
    "MODEL_MAX_TOKENS": "1000",
    "TAVILY_MAX_RESULTS": "5",
    "PINECONE_INDEX_NAME": os.environ.get("PINECONE_INDEX_NAME", "telegram-ai-agent"),
    "S3_DOCUMENT_BUCKET": os.environ["S3_DOCUMENT_BUCKET"],
    "AGENTCORE_REGION": region,
    "AGENTCORE_INVOKE_TIMEOUT": "240",
}
if os.environ.get("AGENT_RUNTIME_ARN"):
    env_map["AGENTCORE_RUNTIME_ARN"] = os.environ["AGENT_RUNTIME_ARN"]
# Option B (in-process) OR emergency fallback: AGENTCORE_RUNTIME_ARN is omitted (defaults to "").

# Option C2 (remote agent only) uses 0.5 vCPU / 1 GB (1024 MiB).
# Option B (in-process agent) - recommend 1 vCPU / 2 GB (set CPU="1024", MEMORY="2048" below).
CPU = os.environ.get("ECS_TASK_CPU", "512")
MEMORY = os.environ.get("ECS_TASK_MEMORY", "1024")

taskdef = {
    "family": "tg-fastapi-task",
    "taskRoleArn": os.environ["TASK_ROLE_ARN"],
    "executionRoleArn": os.environ["EXECUTION_ROLE_ARN"],
    "networkMode": "awsvpc",
    "requiresCompatibilities": ["FARGATE"],
    "cpu": CPU,
    "memory": MEMORY,
    "runtimePlatform": {
        "cpuArchitecture": "ARM64",
        "operatingSystemFamily": "LINUX",
    },
    "containerDefinitions": [
        {
            "name": "app",
            "image": os.environ["API_IMAGE_URI"],
            "essential": True,
            "portMappings": [{"containerPort": 8000, "hostPort": 8000, "protocol": "tcp"}],
            "environment": [{"name": k, "value": str(v)} for k, v in env_map.items()],
            "secrets": secrets,
            "logConfiguration": {
                "logDriver": "awslogs",
                "options": {
                    "awslogs-group": "/ecs/tg-fastapi",
                    "awslogs-region": region,
                    "awslogs-stream-prefix": "ecs",
                },
            },
            "healthCheck": {
                "command": ["CMD-SHELL", "python -c \"import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5)\""],
                "interval": 30,
                "timeout": 10,
                "retries": 3,
                "startPeriod": 60,
            },
        }
    ],
}
with open("taskdef-ecs.json", "w") as f:
    json.dump(taskdef, f, indent=2)
print(f"Wrote taskdef-ecs.json (cpu={CPU}, memory={MEMORY}, env vars={len(env_map)}, secrets={len(secrets)})")
PY

# API_IMAGE_URI must be exported on Mac before running the script above!
# (If you get KeyError 'API_IMAGE_URI', run: export API_IMAGE_URI="${ECR_REGISTRY}/${API_ECR_REPO}:v1" and re-run.)
```

(`API_IMAGE_URI` defaults to `${ECR_REGISTRY}/${API_ECR_REPO}:v1` above — make sure you already built and pushed that tag via Section 8.4, or build & push it first.)

Register the task definition and create the service:

```bash
aws ecs register-task-definition \
  --cli-input-json file://taskdef-ecs.json \
  --region "$AWS_REGION" \
  --query 'taskDefinition.taskDefinitionArn' --output text

# Use the family:revision (or full ARN) returned above:
export TASK_DEF_ARN=$(aws ecs describe-task-definition --task-definition tg-fastapi-task --region "$AWS_REGION" --query 'taskDefinition.taskDefinitionArn' --output text)

SUBNET_LIST=$(echo "$SUBNET_IDS" | tr ',' ' ')

aws ecs create-service \
  --cluster "$CLUSTER_NAME" \
  --service-name tg-fastapi-svc \
  --task-definition "$TASK_DEF_ARN" \
  --desired-count 1 \
  --launch-type FARGATE \
  --health-check-grace-period-seconds 90 \
  --deployment-configuration "minimumHealthyPercent=0,maximumPercent=100,deploymentCircuitBreaker={enable=true,rollback=true}" \
  --network-configuration "awsvpcConfiguration={subnets=[$SUBNET_LIST],securityGroups=[$TASK_SG_ID],assignPublicIp=ENABLED}" \
  --load-balancers "targetGroupArn=$TG_ARN,containerName=app,containerPort=8000" \
  --tags key=project,value=telegram-ai-demo \
  --region "$AWS_REGION" >/dev/null
```

Explain the deployment settings:
- `desired-count 1` — only one FastAPI/PTB instance handling Telegram updates (protects `/login` `ConversationHandler` memory and keeps ALB routing simple).
- `minimumHealthyPercent=0, maximumPercent=100` — on deployment ECS stops the old task, then starts the new one (~30–60s window while ALB has no healthy targets). Why not `minimumHealthyPercent=100, maximumPercent=200` (zero-downtime blue/green overlap)? Because two tasks briefly both run `lifespan` and `set_webhook` and both register as healthy targets — harmless for webhook delivery (both point to same DB), except Telegram approval callback updates could be load-balanced to either task (which is actually fine since Phase 2 approval state is atomic in Postgres!). Both work; `0/100` is simplest and cheapest because you never run 2 tasks concurrently (avoiding 2× Fargate + IPv4 billing during every deploy).
- `deploymentCircuitBreaker enable=true, rollback=true` — if new image crashes on startup and never passes `/health`, ECS automatically rolls back to the previous working task definition (instead of looping broken deployments).

Wait until the service is stable and test HTTPS via the ALB:

```bash
aws ecs wait services-stable --cluster "$CLUSTER_NAME" --services tg-fastapi-svc --region "$AWS_REGION"
curl -sS "https://${DOMAIN}/health"; echo ""
```

---

### 9.5 Pattern 2 — Budget ECS Fargate without ALB (Caddy sidecar + task public IP)

This saves **~$25/mo** by skipping ALB entirely. Trade-off: the task's public IP changes if ECS replaces the task, so you update a DNS `A` record (e.g. DuckDNS) whenever you redeploy or replace the task.

How Caddy reaches FastAPI: in ECS `awsvpc` network mode, **all containers inside the same task share one network namespace (including `127.0.0.1`)**. So Caddy proxies to `127.0.0.1:8000`. The task security group only allows inbound `80`/`443` from the internet (port `8000` is **not** allowed from `0.0.0.0/0`, so the internet can only reach FastAPI through Caddy HTTPS).

#### Step A — Security group allowing 80/443 to the task

```bash
export TASK_SG_CADDY_NAME="tg-ecs-task-caddy-sg"
export TASK_SG_ID=$(aws ec2 create-security-group \
  --group-name "$TASK_SG_CADDY_NAME" --description "Fargate Caddy sidecar SG (80/443 public, 8000 closed)" \
  --vpc-id "$VPC_ID" --region "$AWS_REGION" --query 'GroupId' --output text 2>/dev/null || \
  aws ec2 describe-security-groups --filters "Name=group-name,Values=$TASK_SG_CADDY_NAME" "Name=vpc-id,Values=$VPC_ID" --query 'SecurityGroups[0].GroupId' --output text --region "$AWS_REGION")

aws ec2 authorize-security-group-ingress --group-id "$TASK_SG_ID" --region "$AWS_REGION" --protocol tcp --port 80 --cidr 0.0.0.0/0 2>/dev/null || true
aws ec2 authorize-security-group-ingress --group-id "$TASK_SG_ID" --region "$AWS_REGION" --protocol tcp --port 443 --cidr 0.0.0.0/0 2>/dev/null || true
```

#### Step B — Build a tiny Caddy image containing your `Caddyfile` and push to ECR

Baking `Caddyfile` into a small Caddy image avoids Docker Hub anonymous pull limits at task runtime, avoids EFS mount costs (~$0.30/GB-month + mount target complexity), and keeps certs automatic via Caddy's own Let's Encrypt integration.

Run from your Mac in repo root:

```bash
export DOMAIN="your-sub.duckdns.org"   # your DuckDNS domain or your own domain
export CADDY_REPO="tg-caddy-proxy"

aws ecr create-repository --repository-name "$CADDY_REPO" --region "$AWS_REGION" >/dev/null 2>&1 || true

mkdir -p /tmp/caddy-build
cat > /tmp/caddy-build/Caddyfile <<EOF
${DOMAIN} {
    encode zstd gzip
    reverse_proxy 127.0.0.1:8000 {
        transport http {
            read_timeout 300s
            write_timeout 300s
        }
    }
}
EOF

cat > /tmp/caddy-build/Dockerfile.caddy <<'EOF'
FROM --platform=linux/arm64 public.ecr.aws/docker/library/caddy:2-alpine
COPY Caddyfile /etc/caddy/Caddyfile
EOF

export CADDY_IMAGE_URI="${ECR_REGISTRY}/${CADDY_REPO}:v1"
docker buildx build --platform linux/arm64 \
  -f /tmp/caddy-build/Dockerfile.caddy \
  -t "$CADDY_IMAGE_URI" \
  --push /tmp/caddy-build

echo "Pushed Caddy image: $CADDY_IMAGE_URI"
```

> **Certificate persistence note:** Without an EFS volume mounted at `/data`, Caddy stores Let's Encrypt certificates on the task's ephemeral container filesystem. When the task is replaced, Caddy requests a fresh certificate on boot (takes ~10–30s once DNS points at the new IP). Let's Encrypt's limit is **5 duplicate certificates per domain per week** — so don't redeploy/restart a bare task >4 times in one week with the exact same domain without persistent cert storage. For normal demo usage (a few restarts), this is fine. If running for weeks with frequent redeploys, either use Pattern 1 (ALB + ACM) or attach an EFS volume to `/data` (adds EFS mount targets in 2 AZs).

#### Step C — Register two-container task definition and create service

Make sure `app` image is built/pushed (Section 8.4) and `/tmp/ecs-secrets-refs.json` exists (Section 9.2). Export `API_IMAGE_URI`, `CADDY_IMAGE_URI`, `TASK_ROLE_ARN`, `EXECUTION_ROLE_ARN`, `DOMAIN`, and run:

```bash
export API_IMAGE_URI="${API_IMAGE_URI:-${ECR_REGISTRY}/${API_ECR_REPO}:v1}"
export CADDY_IMAGE_URI="${ECR_REGISTRY}/${CADDY_REPO}:v1"
export TASK_ROLE_ARN="${TASK_ROLE_ARN:-$(aws iam get-role --role-name "$TASK_ROLE_ECS" --region "$AWS_REGION" --query 'Role.Arn' --output text)}"
export EXECUTION_ROLE_ARN="${EXECUTION_ROLE_ARN:-$(aws iam get-role --role-name "$EXEC_ROLE_ECS" --region "$AWS_REGION" --query 'Role.Arn' --output text)}"
export WEBHOOK_BASE_URL="https://${DOMAIN}"
export BACKEND_BASE_URL="https://${DOMAIN}"
export S3_DOCUMENT_BUCKET="$S3_BUCKET"
export AGENT_RUNTIME_ARN="${AGENT_RUNTIME_ARN:-}"

.venv/bin/python - <<'PY'
import json, os
region = os.environ["AWS_REGION"]
env_map = {
    "APP_ENV": "production",
    "AWS_REGION": region,
    "WEBHOOK_BASE_URL": os.environ["WEBHOOK_BASE_URL"],
    "WEBHOOK_PATH": "/telegram/webhook",
    "BACKEND_BASE_URL": os.environ["BACKEND_BASE_URL"],
    "DATABASE_SSL": "true",
    "JWT_ALGORITHM": "HS256",
    "MODEL_NAME": os.environ.get("MODEL_NAME", "gpt-4o-mini"),
    "EMBEDDING_MODEL": "text-embedding-3-small",
    "MODEL_TIMEOUT": "30",
    "TAVILY_MAX_RESULTS": "5",
    "PINECONE_INDEX_NAME": os.environ.get("PINECONE_INDEX_NAME", "telegram-ai-agent"),
    "S3_DOCUMENT_BUCKET": os.environ["S3_DOCUMENT_BUCKET"],
    "AGENTCORE_REGION": region,
    "AGENTCORE_INVOKE_TIMEOUT": "240",
}
if os.environ.get("AGENT_RUNTIME_ARN"):
    env_map["AGENTCORE_RUNTIME_ARN"] = os.environ["AGENT_RUNTIME_ARN"]

taskdef = {
    "family": "tg-fastapi-caddy-task",
    "taskRoleArn": os.environ["TASK_ROLE_ARN"],
    "executionRoleArn": os.environ["EXECUTION_ROLE_ARN"],
    "networkMode": "awsvpc",
    "requiresCompatibilities": ["FARGATE"],
    "cpu": os.environ.get("ECS_TASK_CPU", "512"),
    "memory": os.environ.get("ECS_TASK_MEMORY", "1024"),
    "runtimePlatform": {"cpuArchitecture": "ARM64", "operatingSystemFamily": "LINUX"},
    "containerDefinitions": [
        {
            "name": "app",
            "image": os.environ["API_IMAGE_URI"],
            "essential": True,
            "environment": [{"name": k, "value": str(v)} for k, v in env_map.items()],
            "secrets": json.load(open("/tmp/ecs-secrets-refs.json")),
            "logConfiguration": {
                "logDriver": "awslogs",
                "options": {"awslogs-group": "/ecs/tg-fastapi", "awslogs-region": region, "awslogs-stream-prefix": "app"},
            },
        },
        {
            "name": "caddy",
            "image": os.environ["CADDY_IMAGE_URI"],
            "essential": True,
            "portMappings": [
                {"containerPort": 80, "hostPort": 80, "protocol": "tcp"},
                {"containerPort": 443, "hostPort": 443, "protocol": "tcp"},
            ],
            "dependsOn": [{"containerName": "app", "condition": "START"}],
            "logConfiguration": {
                "logDriver": "awslogs",
                "options": {"awslogs-group": "/ecs/tg-fastapi", "awslogs-region": region, "awslogs-stream-prefix": "caddy"},
            },
        },
    ],
}
with open("taskdef-ecs-caddy.json", "w") as f:
    json.dump(taskdef, f, indent=2)
print("Wrote taskdef-ecs-caddy.json")
PY

aws ecs register-task-definition --cli-input-json file://taskdef-ecs-caddy.json --region "$AWS_REGION" >/dev/null
export TASK_DEF_ARN=$(aws ecs describe-task-definition --task-definition tg-fastapi-caddy-task --region "$AWS_REGION" --query 'taskDefinition.taskDefinitionArn' --output text)
SUBNET_LIST=$(echo "$SUBNET_IDS" | tr ',' ' ')

# Create or update service (no --load-balancers flag because Caddy is our load balancer)
aws ecs create-service \
  --cluster "$CLUSTER_NAME" \
  --service-name tg-fastapi-caddy-svc \
  --task-definition "$TASK_DEF_ARN" \
  --desired-count 1 \
  --launch-type FARGATE \
  --deployment-configuration "minimumHealthyPercent=0,maximumPercent=100,deploymentCircuitBreaker={enable=true,rollback=true}" \
  --network-configuration "awsvpcConfiguration={subnets=[$SUBNET_LIST],securityGroups=[$TASK_SG_ID],assignPublicIp=ENABLED}" \
  --tags key=project,value=telegram-ai-demo \
  --region "$AWS_REGION" >/dev/null 2>&1 || \
aws ecs update-service \
  --cluster "$CLUSTER_NAME" \
  --service tg-fastapi-caddy-svc \
  --task-definition "$TASK_DEF_ARN" \
  --desired-count 1 \
  --force-new-deployment \
  --region "$AWS_REGION" >/dev/null

aws ecs wait services-stable --cluster "$CLUSTER_NAME" --services tg-fastapi-caddy-svc --region "$AWS_REGION"
```

#### Step D — Find the task's public IP, set DNS, and verify HTTPS

```bash
# Helper: get the public IP of the currently running task in tg-fastapi-caddy-svc
export TASK_ARN=$(aws ecs list-tasks --cluster "$CLUSTER_NAME" --service-name tg-fastapi-caddy-svc --desired-status RUNNING --region "$AWS_REGION" --query 'taskArns[0]' --output text)
export ENI_ID=$(aws ecs describe-tasks --cluster "$CLUSTER_NAME" --tasks "$TASK_ARN" --region "$AWS_REGION" \
  --query "tasks[0].attachments[0].details[?name=='networkInterfaceId'].value | [0]" --output text)
export TASK_PUBLIC_IP=$(aws ec2 describe-network-interfaces --network-interface-ids "$ENI_ID" --region "$AWS_REGION" --query 'NetworkInterfaces[0].Association.PublicIp' --output text)
echo "Current task public IP: $TASK_PUBLIC_IP"
```

- **DuckDNS:** set the domain's IP to `$TASK_PUBLIC_IP` on https://www.duckdns.org (or via API `curl "https://www.duckdns.org/update?domains=<subdomain>&token=<duckdns-token>&ip=$TASK_PUBLIC_IP"`). Do **not** hardcode that DuckDNS token into ECS env vars — run it from your Mac when you redeploy.
- **Own domain:** update the `A` record for `$DOMAIN` to `$TASK_PUBLIC_IP` (TTL 60s).
- Then verify:

```bash
dig +short "$DOMAIN"    # confirm it returns $TASK_PUBLIC_IP (wait 10-30s for Caddy cert after DNS matches)
curl -sS "https://${DOMAIN}/health"; echo ""
```

If `curl` fails right after a redeploy:
1. Check `dig +short $DOMAIN` — is it still pointing at an **old** task IP? (Most common cause.)
2. Check logs: `aws logs tail /ecs/tg-fastapi --since 15m --region "$AWS_REGION"` (check both `app/...` and `caddy/...` streams).
3. Confirm ports 80 and 443 are open on `TASK_SG_ID` and route table for the subnets has `0.0.0.0/0` to Internet Gateway.

---

### 9.6 Updating the service on ECS when code changes

Whenever you push a new FastAPI image tag (`v2`, `v3`, ...), create a new task definition revision with the new `image` and update the service:

```bash
export API_IMAGE_TAG="v2"
export API_IMAGE_URI="${ECR_REGISTRY}/${API_ECR_REPO}:${API_IMAGE_TAG}"

# Build and push from repo root on Mac (ARM64)
docker buildx build --platform linux/arm64 -f Dockerfile.fastapi -t "$API_IMAGE_URI" --push .

# Re-run the taskdef builder python block for your pattern (ALB -> taskdef-ecs.json, Caddy -> taskdef-ecs-caddy.json),
# then register and update service:
NEW_TASK_DEF=$(aws ecs register-task-definition --cli-input-json file://taskdef-ecs.json --region "$AWS_REGION" --query 'taskDefinition.taskDefinitionArn' --output text)
aws ecs update-service --cluster "$CLUSTER_NAME" --service tg-fastapi-svc --task-definition "$NEW_TASK_DEF" --force-new-deployment --region "$AWS_REGION" >/dev/null
```

(For Caddy pattern, register from `taskdef-ecs-caddy.json` and update service `tg-fastapi-caddy-svc`, then repeat Section 9.5 Step D to get the **new** public IP and update DNS!)

Changing only an env var (e.g., flipping `AGENTCORE_RUNTIME_ARN` between AgentCore ARN and `""` in-process fallback): edit `taskdef-ecs.json`'s `environment` entry, re-run `register-task-definition` + `update-service`. Takes ~60–90 seconds with `minimumHealthyPercent=0` — plan fallbacks during rehearsals, not mid-sentence on stage.

---

## 10. Cheapest path in detail: single EC2 running everything in-process (Option A1)

If AgentCore Runtime is **not** a mandatory requirement for your demo, **Option A1 is my honest #1 recommendation** for live-demo reliability per dollar.

### 10.1 Why Option A1 wins for a pure live demo

1. **Zero application code changes required.** You do not need Section 4 at all (`agent_runtime_entrypoint.py`, remote client, handler edits — skip all of them). `handlers.py` and `chat_service.py` already call `await ask_agent(...)` directly in-process. If you *did* apply Section 4.4 anyway, just leave `agentcore_runtime_arn` at its default `""` and it still calls `ask_agent` directly.
2. **No AgentCore microVM cold starts** — OpenAI client, Pinecone client, and Python imports are already warm in the FastAPI process from the first message.
3. **No cross-service HITL token/database split:** `ask_agent` runs on FastAPI, so the `bot` instance and `chat_id` come straight from PTB, and Phase 1 (`create_and_send_telegram_approval`) and Phase 2 (`handle_approval_callback`) run in the same process and share the same memory/connection pool. You only need `OAUTH_ENCRYPTION_KEY` consistent across restarts (so OAuth tokens stay decryptable).
4. **Simplest debugging:** one container log (`docker compose -f docker-compose.prod.yml logs -f app`) shows webhook receipt, tool calls, MCP approvals, and replies in chronological order.
5. **Cheapest possible bill:** ~$11–18/month all-in for compute+IPv4+EBS (before OpenAI/Tavily usage, which are pennies on `gpt-4o-mini`), and **$0 external database cost** whether you pick Neon free tier or local Docker Postgres.

### 10.2 Prerequisites for Option A1 (same build, different env)

- Use the **same** EC2 instance launch, security group, Elastic IP, Caddyfile, and `Dockerfile.fastapi` from Section 8 (build & push `Dockerfile.fastapi` to ECR per Section 8.4).
- For IAM instance profile on EC2 (`TgFastApiEc2Role`): since FastAPI never calls `InvokeAgentRuntime` in Option A1, attach the **S3-only policy** (`TgFastApiS3Only` block in Section 6.5, with `AGENT_RUNTIME_ARN=""`), plus `TgEc2EcrPull` if pulling from ECR.
- In `/home/ubuntu/app/app.env` (Section 8.5):
  - Leave `AGENTCORE_RUNTIME_ARN` **empty** (`AGENTCORE_RUNTIME_ARN=`) or omit the line entirely.
  - Set `WEBHOOK_BASE_URL=https://<YOUR_DOMAIN>` and `BACKEND_BASE_URL=https://<YOUR_DOMAIN>` with the **dedicated AWS demo bot token** (`TELEGRAM_BOT_TOKEN`).
  - Make sure `OPENAI_API_KEY`, `PINECONE_API_KEY`, `TAVILY_API_KEY`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `OAUTH_ENCRYPTION_KEY`, `JWT_SECRET_KEY`, `ADMIN_PASSWORD` are all set in `app.env` (since FastAPI itself now runs the agent, embeddings, RAG, Tavily, and MCP client — all of them run on FastAPI here).
  - If you applied Section 4.5 to `handlers.py`/`chat_service.py`, those files call `get_settings().agentcore_runtime_arn` — with `AGENTCORE_RUNTIME_ARN=` empty, they take the `else: ask_agent(...)` branch. (If you didn't touch Section 4 at all, they call `ask_agent` unconditionally.)
- For Option B (Fargate in-process): use Section 9 with `AGENT_RUNTIME_ARN=""` (unset in task def) and S3-only task role policy. Set `ECS_TASK_CPU=1024`, `ECS_TASK_MEMORY=2048` (1 vCPU / 2 GB ARM) for comfortable in-process headroom (costs ~$28.84/mo compute + $3.65 IPv4 without ALB, or ~$55/mo with ALB).

### 10.3 Option A1 database choice: Neon free tier vs local Docker Postgres on EC2

**Choice 1 (Recommended): Neon free Postgres (already described in Section 5.5)**
- Set `DATABASE_URL=postgresql+asyncpg://<USER>:<PASS>@<NEON_HOST>/<DBNAME>?sslmode=require` and `DATABASE_SSL=true` in `app.env`.
- Pros: data survives EC2 replacement, backups/monitoring handled by Neon, works identically across EC2/ECS. Cons: slightly higher DB round-trip latency (~5–15ms in same AWS region vs <1ms local container).

**Choice 2: Local Docker Postgres 16 on the same EC2 (everything self-contained on one VM)**
If you want zero external database dependencies and <1ms DB latency on your EC2, add a `db` service and volume to `/home/ubuntu/app/docker-compose.prod.yml` on the EC2 instance:

```yaml
# Merge into /home/ubuntu/app/docker-compose.prod.yml (full example):
services:
  db:
    image: postgres:16-alpine
    restart: unless-stopped
    environment:
      POSTGRES_USER: postgres
      POSTGRES_DB: telegram_bot
      POSTGRES_PASSWORD: ${LOCAL_PG_PASSWORD}   # supplied via /home/ubuntu/app/.env (chmod 600)
    volumes:
      - pgdata:/var/lib/postgresql/data
    # NO "ports:" section -> port 5432 is NOT published to EC2 host or internet!
    # Reachable only by sibling containers on the compose network at host "db".
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres -d telegram_bot"]
      interval: 10s
      timeout: 5s
      retries: 5
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"

  app:
    image: ${API_IMAGE_URI}
    restart: unless-stopped
    env_file:
      - ./app.env
    expose:
      - "8000"
    depends_on:
      db:
        condition: service_healthy
    logging:
      driver: json-file
      options:
        max-size: "10m"
        max-file: "3"

  caddy:
    image: caddy:2-alpine
    restart: unless-stopped
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
      - caddy_data:/data
      - caddy_config:/config
    depends_on:
      - app

volumes:
  pgdata:
  caddy_data:
  caddy_config:
```

Then in `/home/ubuntu/app/.env` (Compose interpolation file — append these, keeping `API_IMAGE_URI`):

```bash
# Generate a random hex password (URL-safe, no encoding needed) and add it to both .env and app.env
PGPASS=$(openssl rand -hex 24)
echo "LOCAL_PG_PASSWORD=$PGPASS" >> /home/ubuntu/app/.env
chmod 600 /home/ubuntu/app/.env

# Append/update app.env (app.env is also chmod 600):
sed -i '/^DATABASE_URL=/d; /^DATABASE_SSL=/d' /home/ubuntu/app/app.env
echo "DATABASE_URL=postgresql+asyncpg://postgres:${PGPASS}@db:5432/telegram_bot" >> /home/ubuntu/app/app.env
echo "DATABASE_SSL=false" >> /home/ubuntu/app/app.env
unset PGPASS

docker compose -f docker-compose.prod.yml up -d
```

> **Critical SSL gotcha with Docker-internal Postgres (`host = db`):** In `core/database.py`, automatic SSL detection only treats `localhost`, `127.0.0.1`, `::1`, and `""` as local. The Compose hostname **`db` is not in `_LOCAL_HOSTS`**, so unless you set **`DATABASE_SSL=false`** explicitly (or `?sslmode=disable` in the URL — `database.py` reads `sslmode` before stripping it and disables SSL for `disable`/`allow`), `database.py` sets `ssl="require"` and fails to connect to a non-SSL Docker Postgres with `asyncpg` SSL errors. The `DATABASE_SSL=false` line above prevents that failure completely. (Do **not** set `DATABASE_SSL=false` for Neon — Neon requires SSL.)

Also note: `main.py` calls `create_tables()` on startup, which creates all tables in this fresh local Postgres DB automatically. And because S3 is still on AWS via IAM role (`S3_DOCUMENT_BUCKET`), document uploads still work — only Postgres is local.

**Backup / moving local DB data before terminating EC2** (optional, run on EC2):
```bash
cd /home/ubuntu/app
docker compose -f docker-compose.prod.yml exec -T db pg_dump -U postgres -d telegram_bot > /home/ubuntu/backup-$(date +%F).sql
# Copy it to your Mac from your Mac terminal:
# scp -i ~/.ssh/tg-demo-key.pem ubuntu@<EIP>:/home/ubuntu/backup-<DATE>.sql ./
```

<!-- PART_4 -->
