# CLAUDE.md — TelcoResolve

> Guidance for Claude (and for the teammate using it) working in this repository.
> Repo: https://github.com/Intrapreneur78078/telcoresolve
> Read this file fully before answering questions or changing code. `LEARNING.md` has the
> step-by-step reasoning behind every decision; `HANDOFF.md` has the short deployment notes.

---

## 0. How to work with the person using this file

- The person reading with you is a **teammate who did not build the core agent**. Their first job
  is to **understand the whole system**, then **own the AWS migration** (Part B of this file).
- Explain in plain language first, then show the code. When asked "why", give the reason AND the
  alternative that was rejected (this is how the project was taught; see `LEARNING.md`).
- Before changing code: read the relevant files, run the tests, keep changes small, add a test,
  and add a short note to `LEARNING.md` for any non-obvious decision or bug.
- Work on a **branch** and open a **pull request**; never push to `main` directly. CI must be green.
- **Never commit secrets** (`.env`, API keys, database URLs). Never print secret values in chat.
- **Never change money logic casually.** The policy engine (`app/policy.py`) and the answer key
  (`data/scenarios.json`) must agree; `tests/test_policy.py` enforces it. If a rule changes,
  change the policy document, the code and the answer key together, and say so in the PR.

---

# PART A — THE PROJECT, START TO END

## A1. What TelcoResolve is (one paragraph)

TelcoResolve is an **agentic AI workflow** that resolves **real US telecom billing complaints**
(tweets to @comcastcares, @TMobileHelp, @sprintcare, ...). For each complaint it: understands the
messy text (LLM), looks up the customer's account (tools), **decides the outcome with
deterministic code** (policy engine), retrieves relevant FCC regulations and guidance (hybrid RAG +
reranking), drafts a reply with citations (LLM), **verifies the draft with 7 code checks**
(hallucination/safety), then either acts automatically (credit ≤ $10, explanations, tickets) or
**pauses for a human** (credits > $10, legal threats, failed checks). Every step is audited.

Built for an Incedo AI-engineer intern assignment: "agentic workflow that interprets a business
request, reasons across steps, retrieves enterprise knowledge, calls tools/APIs, returns
structured output, with human-in-the-loop approval, hallucination checks, evaluation metrics,
failure handling, and deployment as a production-ready service". Budget: **$0** (free tiers).

### Who uses it
| Person | Role |
|---|---|
| Customer | Tweets the complaint. Never sees our site. |
| Company CRM / social tool | In production, sends each complaint to `POST /v1/runs` automatically. |
| Billing support employee | Uses the console's **Approvals** page to approve/reject credits > $10. |
| Supervisor | Handles legal threats and credits > $200 (also via Approvals). |
| Demo presenter | Uses **Resolve a complaint** to simulate "a new tweet arrived". |

### The single most important design rule
**The LLM never decides money.** The LLM reads (classification, query rewriting) and writes (the
reply). Plain Python decides the action, amount and approval level from account data, and plain
Python checks that the reply matches. Everything else follows from this.

---

## A2. Architecture

```
complaint ─► understand (LLM) ─► gather_evidence (4 read-only tools) ─► decide (policy engine, CODE)
          ─► retrieve (policy by label + hybrid search + rerank) ─► draft (LLM, with citations)
          ─► verify (7 CODE checks) ─┬─ fails 1st time ─► draft again (with the problems as feedback)
                                     └─► route ─┬─ ≤ $10 / no money ─────────────► execute ─► finalize
                                                └─ > $10, legal, checks failed ─► human_review (PAUSE)
                                                       ├─ approve ─► execute ─► finalize
                                                       └─ reject  ─► finalize (manual_review ticket)
```

- Implemented as a **LangGraph `StateGraph`** in `app/agent/graph.py`.
- State is **checkpointed in Postgres** (LangGraph `PostgresSaver`) after every node, so a run paused
  at `human_review` survives restarts and is resumed with `Command(resume=...)`.
- Only `execute` changes data (credit / ticket), and it is **idempotent**.

### Stack
Python 3.11 · `uv` (deps + lock) · LangGraph 1.x · Groq (`openai/gpt-oss-120b`, fallback
`openai/gpt-oss-20b`) · Jina (`jina-embeddings-v3`, `jina-reranker-v2-base-multilingual`) ·
Neon Postgres 16 + pgvector · SQLAlchemy 2 + psycopg 3 · FastAPI · Streamlit · Docker ·
GitHub Actions · Render.

---

## A3. Repository map

```
app/
  config.py            Settings from env vars (pydantic-settings); secrets as SecretStr; fail fast
  db.py                SQLAlchemy engine (pool_pre_ping for Neon sleep), session_scope()
  models.py            Tables: billing (customers, accounts, bills, bill_lines, payments, outages,
                       fee_waivers, complaint_links) + agent output (resolutions, applied_credits,
                       tickets, audit_events)
  seed.py              Builds mock billing data from data/scenarios.json (fixed date 2026-11-20)
  policy.py            THE POLICY ENGINE: load_facts(), decide(), escalation words, approval limits
  tools.py             Read-only tools: find_account, get_bills, get_outages, get_payments
  privacy.py           mask(): PII masking before any LLM call
  llm/groq.py          Groq client: strict JSON schema, retries (retry-after), fallback model, budget
  rag/chunking.py      Structure-aware chunking with citation labels (POL-4, 47 CFR 76.309(c)(3))
  rag/jina.py          Jina embeddings + rerank client (retries, batching, token counting)
  rag/store.py         knowledge_chunks table (pgvector + tsvector), build_index, Retriever (hybrid,
                       weighted RRF, rerank, graceful degradation), fetch_by_label
  agent/understand.py  LLM step 1 -> Understanding (issue_type, summary, search_query, amount, legal)
  agent/pipeline.py    gather_evidence(), gather_knowledge()
  agent/draft.py       LLM step 2 -> Draft (reply, internal note, citations, credit_mentioned)
  agent/verify.py      check_draft(): the 7 hallucination/safety checks
  agent/actions.py     The only writers: apply_credit, create_ticket, save_resolution, audit (idempotent)
  agent/graph.py       LangGraph graph, Deps (dependency injection), start_run, resume_run
  agent/runtime.py     Real deps + PostgresSaver (single connection or pool)
  api/main.py          FastAPI app (create_app / app_factory)
console/app.py         Streamlit console (talks ONLY to the API)
prompts/               understand.md, draft.md (versioned prompts; version saved with results)
knowledge/sources/     5 real documents as text + index.json (provenance)
knowledge/manual/      PDFs saved by hand when fcc.gov blocked scripts (403)
knowledge/internal/    resolution_policy.md (illustrative internal policy, v1.1)
data/complaints_sample.jsonl   500 real cleaned complaints (fixed sample, seed 42)
data/scenarios.json            25 real complaints + mocked accounts + EXPECTED outcomes (answer key)
scripts/               fetch_complaints, clean_complaints, fetch_knowledge, seed_db, build_index,
                       search, run_one, review, check_jina, check_groq, show_chunks
evals/                 retrieval_eval, understand_eval, e2e_eval (+ results/*.json)
tests/                 126 tests (fakes + in-memory SQLite; no network, no tokens)
Dockerfile, start.sh   One image, two roles (APP_ROLE=console -> Streamlit, else API)
render.yaml            Render blueprint (2 free services, Singapore)
.github/workflows/ci.yml   ruff + pytest + docker build on every push/PR
LEARNING.md            Every step: what, why, why-not, mentor questions, bugs and lessons
HANDOFF.md             Short deployment notes
```

---

## A4. Data (what is real, what is mocked)

| Data | Source | Real? |
|---|---|---|
| Complaints | "Customer Support on Twitter" (HF mirror `TNE-AI/customer-support-on-twitter-conversation`, original Kaggle CC BY-NC-SA, non-commercial) | Real |
| Regulations | eCFR API: 47 CFR 64.2401 (truth-in-billing), 76.309 (cable customer service, credits/refunds), 76.1619 (cable bills) | Real |
| Consumer guidance | FCC PDFs: Understanding Your Telephone Bill; Consumer Protections for Cable Bills | Real |
| Resolution policy | `knowledge/internal/resolution_policy.md`, written by us, labelled illustrative | Ours |
| Accounts, bills, outages, payments | Mocked; each built to match one real complaint | Mocked |

Pipeline: 794,335 conversations → 89,534 from 6 US telecom accounts → 10,889 billing complaints
(keyword filter) → 10,870 cleaned (HTML unescape, links removed, `@123456`→`@user`, dedupe) →
500-row fixed sample → **25 hand-labelled scenarios** in `data/scenarios.json`.

**The answer key** (`data/scenarios.json`) was written from the policy BEFORE the agent existed.
It covers every path, including traps: 6-hour outage (no credit), repeat late fee (no waiver),
a real duplicate charge whose author threatens court (escalate, not credit), ads/jokes
(not billing), no linked account (ask privately).

Mocked account ids: scenario *i* (1-based, in file order) → `ACC-000i` (e.g. `ACC-0001` has the
duplicate $64.99 plan line; `ACC-0007` an unauthorized $4.99 movie; `ACC-0011` a 6-hour outage).

---

## A5. The policy engine (`app/policy.py`) — read this carefully

`decide(issue_type, complaint, facts, auto_limit, today, llm_says_legal) -> Decision(action,
credit, approval, policy, reasons)`. First matching rule wins:

1. `not_billing` → `no_action` (POL-8)
2. Legal/regulator words (word filter) **or** LLM legal flag → `escalate`, supervisor (POL-10)
3. No account found → `ask_account` (POL-11)
4. `price_or_fee_question` → `explain` (POL-6); `other_billing` → `ticket` (POL-7)
5. Credit rules:
   - POL-2 duplicate: same description + amount twice on the current bill → refund the extra
   - POL-3 unauthorized: lines with `authorized=False`, all bills → sum
   - POL-4 outage: outages ≥ 24 h → `monthly_price / 30 × full days`, plus fees whose
     description mentions the outage
   - POL-5 late fee: no waiver in the last 365 days → waive it
6. Credit 0 → `explain`; credit > $200 → `escalate` (POL-9); else `credit` with approval
   `auto` (≤ $10) or `human` (≤ $200)

Money uses `Decimal` + `ROUND_HALF_UP`. Escalation regex uses word boundaries ("issue" ≠ "sue").
Worked examples: 28 h outage on $79.99 → $2.67 auto; 30 h outage + $60 tech fee on $85 → $62.83
human.

---

## A6. Retrieval (RAG)

- 83 chunks from 6 documents; each chunk starts with `"<doc title> | <label>"` (contextual chunking).
- Splitters per document type (policy by section, regulations by paragraph markers with a
  roman-numeral fix, PDFs by heading with page boilerplate removed).
- **The decided policy section is fetched directly by label** (`fetch_by_label`), plus POL-12 for
  credits. **Search is only for supporting regulations/guidance**, with the policy doc excluded
  (metadata filter).
- Search = vector (pgvector HNSW, top 10) + keyword (Postgres full-text, OR query, top 10) →
  **weighted RRF** (vector 1.0, keyword 0.3) → **Jina rerank** → top 5.
- Degradation: embeddings down → keyword only; reranker down → RRF order; flagged `degraded`.
- Measured (18 gold queries): keyword 0.33 hit@5; vector 0.78; hybrid 0.61; hybrid+rerank 0.78 with
  best hit@1 0.72. LLM query rewriting raised hit@5 on raw tweets 0.70 → 0.80.

---

## A7. LLM steps

- **Masking first** (`app/privacy.py`): emails, URLs, cards, phones, long account numbers,
  personal handles, zip codes → tags. Money, durations, company handles kept.
- **Groq client**: strict JSON schema from Pydantic (`strict_schema()`), temperature 0,
  `reasoning_effort: low`, retries honouring `retry-after` (≤ 20 s), fallback model, per-run token
  budget (20,000) → `BudgetExceeded` → run marked failed for a human.
- **Understand** (prompt `prompts/understand.md` v2): issue type (the policy's 7), neutral summary,
  clean search query, disputed amount, legal flag, sentiment. Complaint wrapped in `<complaint>`
  tags and treated as data (prompt-injection defence). Accuracy 96% (24/25).
- **Draft** (prompt `prompts/draft.md` v1): reply ≤ 120 words, internal note, citations,
  `credit_mentioned`. The decision is given; the LLM must not change it.

### The 7 checks (`app/agent/verify.py`)
1. citations ⊂ provided labels and include the decided POL section
2. `credit_mentioned` == decided credit (to the cent)
3. every `$` amount in the reply ∈ decision/evidence amounts
4. no credit/refund promise unless action is `credit`
5. credit replies mention "next billing cycle" (POL-12 / 47 CFR 76.309(c)(3))
6. `ask_account` replies point to a private/direct message
7. no masked tags, long numbers or internal IDs (`ACC-`, `BIL-`)

Fail → one redraft with the problems as feedback → still failing → human review.

---

## A8. Human-in-the-loop, idempotency, audit

- `human_review` node calls `interrupt(...)`; the API resumes it with
  `{"decision": "approve"|"reject", "reviewer": name, "reply": edited?, "reason": why?}`.
- Edited replies go through the same 7 checks; a failing edit returns to `human_review`.
- **Reject = "a person will handle it"**: creates a `manual_review` ticket (reviewer + reason);
  the complaint counts as handled.
- Idempotency: `run_id` UNIQUE on `applied_credits`/`tickets` (approve twice = once), and
  `start_run` returns the existing run for a complaint whose run is running / pending / completed /
  rejected (status `duplicate`). Only `failed` runs may be retried.
- Every node writes an `audit_events` row; `resolutions` holds status and reviewer.
- `POST /v1/admin/reset-demo` (API key + `DEMO_MODE=true`) clears runs, credits, tickets, audit,
  custom complaints and checkpoints. Set `DEMO_MODE=false` anywhere real.

---

## A9. API and console

| Endpoint | Purpose |
|---|---|
| `GET /health` | `{"status":"ok","db":true}` |
| `GET /v1/samples` | 25 demo complaints |
| `POST /v1/runs` | `{"complaint_id": ...}` or `{"text": ..., "account_id": "ACC-0001"}` |
| `GET /v1/runs?status=pending_review` | approvals queue |
| `GET /v1/runs/{run_id}` | everything for one run incl. audit |
| `POST /v1/runs/{run_id}/decision` | approve/reject (409 if not waiting) |
| `POST /v1/admin/reset-demo` | demo reset |

Write endpoints require header `X-API-Key` when `API_KEY` is set. Interactive docs at `/docs`.

Console (`console/app.py`, env `API_URL`, `API_KEY`): pages Resolve a complaint / Approvals /
History (+ Demo tools). It waits for the API's `/health` on first load (free hosting cold start).

---

## A10. Running locally

```bash
uv sync
cp .env.example .env    # Windows: copy .env.example .env
# fill GROQ_API_KEY, JINA_API_KEY, DATABASE_URL (Postgres with pgvector), optional API_KEY
uv run python scripts/seed_db.py --reset      # billing tables + mock accounts
uv run python scripts/build_index.py          # embed 83 chunks (~10K Jina tokens)
uv run uvicorn app.api.main:app_factory --factory --port 8000     # terminal 1
uv run streamlit run console/app.py                               # terminal 2 (API_URL defaults to localhost:8000)
```
Quick checks: `uv run python scripts/check_groq.py`, `uv run python scripts/check_jina.py`,
`uv run python scripts/run_one.py a4e6c8ab` (one complaint through the graph).

Tests and lint: `uv run pytest -q` (126 tests, no network) · `uv run ruff check .`

Evals (cost real tokens; run sparingly):
`uv run python -m evals.retrieval_eval` · `uv run python -m evals.understand_eval --skip-retrieval` ·
`uv run python -m evals.e2e_eval` (isolated, resumable; `--fresh` to restart).

Current e2e results: 0 over-credits, 0 missed human reviews, 0 failed runs, credit exact 100%,
approval 100%, action 96%, issue type 96%, checks passed first draft 100%, ~2,750 tokens and
~16 s per complaint.

### Environment variables
| Var | Required | Notes |
|---|---|---|
| `GROQ_API_KEY` | yes | Groq console |
| `JINA_API_KEY` | yes | jina.ai |
| `DATABASE_URL` | yes | `postgresql://user:pass@host/db?sslmode=require`; pgvector needed |
| `API_KEY` | prod yes | protects write endpoints; console must send the same value |
| `DEMO_MODE` | no (default true) | set `false` in any real deployment |
| `APP_ROLE` | no | `console` → Streamlit; anything else → API |
| `API_URL` | console | full `https://...` URL of the API, no trailing slash |
| `PORT` | no | default 8000; platforms usually set it |
| `LLM_MODEL`, `LLM_FALLBACK_MODEL`, `AUTO_APPROVE_LIMIT_USD`, ... | no | see `app/config.py` |

---

## A11. Gotchas already learned (don't relearn them)

- Windows writes CRLF; `.gitattributes` forces LF (Docker/Linux scripts break otherwise).
- Scripts import `app` because the project is an installed package (`[build-system]` in pyproject).
- SQLite ignores foreign keys unless enabled; tests enable them (`tests/conftest.py`).
- In-memory SQLite + threads: tests use `StaticPool` so FastAPI worker threads see the same DB.
- Neon sleeps: `pool_pre_ping=True`. LangGraph PostgresSaver pool needs `autocommit=True`,
  `prepare_threshold=0`, `row_factory=dict_row`.
- Groq strict mode: every field required, `additionalProperties: false`, no `maxLength` keywords.
- fcc.gov blocks scripts (403): use `knowledge/manual/` PDFs (download originals; "Microsoft Print
  to PDF" makes image-only PDFs with no text).
- Streamlit reruns the whole script per click; tabs draw all tabs; use fragments and session state.
- Render: don't put quoted commands in `dockerCommand` (exit 127); env var names must match
  exactly; `API_URL` must be the **API's** https URL; follow redirects.
- Python 3.11: no backslashes inside f-string expressions.

---

## A12. Known limitations (honest list)

1. A new complaint about a charge already credited via another complaint can be credited again
   (fix: mark bill lines as credited).
2. Two identical complaints at the exact same instant could both start runs (fix: DB constraint/lock).
3. Reviewer identity is a typed name (fix: login with roles).
4. Prompt v2 tuned on the same 25 cases it's scored on (fix: held-out set of new labelled complaints).
5. Synchronous runs (~16 s); a job queue is needed for volume.
6. Free-tier limits (Groq tokens/day, Jina allowance, Render sleep).

---

# PART B — MIGRATING TO AWS (the teammate's main task)

## B0. Principles

- **No application code changes are needed.** Same Docker image, same env var names, standard
  Postgres. Only infrastructure changes.
- Keep the region close to the database. Neon runs in **Singapore (`ap-southeast-1`)**; if Neon is
  kept, deploy AWS in `ap-southeast-1` too. If moving to RDS, any region works, but keep app + DB together.
- **Cost guardrail first.** AWS free offers depend on account age (older accounts: 12-month free
  tier; newer accounts: credit-based free plan). Before creating anything:
  1. Check the account's free plan / credits in the Billing console.
  2. Create an **AWS Budget** with an email alert at $1 and $5.
  3. Tag every resource `project=telcoresolve` so it can be found and deleted later.
- Never paste AWS keys into chat or commit them. Prefer **IAM roles** and **OIDC** for CI.

Choose one of two paths:

| | Path 1: EC2 + docker compose | Path 2: ECR + App Runner (or ECS Fargate) + RDS |
|---|---|---|
| Effort | ~2–3 hours | ~half a day |
| Cost | Cheapest (free-tier/credit eligible instance) | App Runner/Fargate/RDS are usually NOT free |
| Ops | You manage one VM | Managed, autoscaling, cloud-native |
| Best for | Demo week on free credits | Showing production-style AWS architecture |

---

## B1. Path 1 — single EC2 instance with docker compose (cheapest)

### 1. Launch the instance
- EC2 → Launch instance: Amazon Linux 2023, a free-tier/credit eligible small type
  (e.g. `t3.micro`/`t2.micro` depending on the account; 1 GB RAM is tight — add swap, below).
- Storage 20–30 GB gp3. Key pair for SSH (or use EC2 Instance Connect / SSM Session Manager).
- Security group inbound: 22 (your IP only), 8000 (API), 8501 (console). Later, prefer 80/443 via
  a reverse proxy.
- Tag: `project=telcoresolve`.

### 2. Install Docker + compose
```bash
sudo dnf update -y
sudo dnf install -y docker git
sudo systemctl enable --now docker
sudo usermod -aG docker ec2-user && newgrp docker
# compose plugin
sudo mkdir -p /usr/local/lib/docker/cli-plugins
sudo curl -SL https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64 \
  -o /usr/local/lib/docker/cli-plugins/docker-compose
sudo chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
# 1 GB instances: add 2 GB swap so the build does not run out of memory
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile swap swap defaults 0 0' | sudo tee -a /etc/fstab
```

### 3. Get the code and secrets
```bash
git clone https://github.com/Intrapreneur78078/telcoresolve.git
cd telcoresolve
nano .env   # GROQ_API_KEY, JINA_API_KEY, DATABASE_URL (Neon), API_KEY, DEMO_MODE=true
chmod 600 .env
```
(Better: store secrets in SSM Parameter Store and write `.env` from it at boot. Fine to start simple.)

### 4. Add `docker-compose.aws.yml` (create this file in the repo, in a PR)
```yaml
services:
  api:
    build: .
    image: telcoresolve:latest
    env_file: .env
    environment:
      PORT: "8000"
    ports: ["8000:8000"]
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request;urllib.request.urlopen('http://localhost:8000/health')"]
      interval: 30s
      timeout: 5s
      retries: 3

  console:
    image: telcoresolve:latest
    depends_on: [api]
    environment:
      APP_ROLE: console
      PORT: "8501"
      API_URL: http://api:8000          # internal docker network name, not localhost
      API_KEY: ${API_KEY}
    ports: ["8501:8501"]
    restart: unless-stopped
```
Note: the console needs only `API_URL` and `API_KEY`; it never needs the database or LLM keys.
`${API_KEY}` is read from `.env` by compose.

### 5. Run and verify
```bash
docker compose -f docker-compose.aws.yml up -d --build
docker compose -f docker-compose.aws.yml ps
curl http://localhost:8000/health          # {"status":"ok","db":true,...}
```
Open `http://<EC2-public-IP>:8501` (console) and `http://<EC2-public-IP>:8000/docs`.

### 6. Optional hardening
- HTTPS: put **Caddy** in front (automatic Let's Encrypt with a domain) and close 8000/8501 to the world.
- Logs to CloudWatch: `logging: driver: awslogs` per service + an instance role with
  `CloudWatchLogsFullAccess` (or a narrower policy).
- Auto-start after reboot is covered by `restart: unless-stopped` + docker enabled at boot.

### 7. Update after a new commit
```bash
cd telcoresolve && git pull && docker compose -f docker-compose.aws.yml up -d --build
```

---

## B2. Path 2 — ECR + App Runner (or ECS Fargate) + RDS (production-style)

### Architecture
```
GitHub Actions ──(OIDC role)──► ECR (image) ──► App Runner service "telcoresolve-api"
                                            └─► App Runner service "telcoresolve-console" (APP_ROLE=console)
App Runner ──(VPC connector)──► RDS Postgres 16 + pgvector (private subnets)   [or keep Neon]
Secrets Manager ──► env vars (GROQ_API_KEY, JINA_API_KEY, DATABASE_URL, API_KEY)
CloudWatch Logs ◄── both services (automatic with App Runner)
```

### Step 1 — ECR repository and first image push
```bash
export AWS_REGION=ap-southeast-1
export ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
aws ecr create-repository --repository-name telcoresolve --region $AWS_REGION \
  --image-scanning-configuration scanOnPush=true --tags Key=project,Value=telcoresolve

aws ecr get-login-password --region $AWS_REGION | \
  docker login --username AWS --password-stdin $ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com

# --platform matters on Apple Silicon Macs (App Runner/Fargate run linux/amd64 by default)
docker build --platform linux/amd64 -t telcoresolve:latest .
docker tag telcoresolve:latest $ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/telcoresolve:latest
docker push $ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/telcoresolve:latest
```

### Step 2 — Database: keep Neon, or move to RDS
**Option A (simplest): keep Neon.** Nothing to do; reuse `DATABASE_URL`. Keep AWS in Singapore.

**Option B: RDS Postgres 16 with pgvector**
1. RDS → Create database → PostgreSQL 16 → smallest instance class your plan allows
   (e.g. `db.t4g.micro`), 20 GB gp3, **not publicly accessible**, in the default VPC's private
   subnets, security group `rds-telcoresolve` (inbound 5432 only from the app's security group /
   VPC connector).
2. Connect once (from a bastion/EC2 in the VPC, or temporarily via psql with access) and run:
   ```sql
   CREATE EXTENSION IF NOT EXISTS vector;
   ```
3. Load data — two ways:
   - **Rebuild (recommended, data is reproducible):**
     ```bash
     DATABASE_URL=postgresql://...rds... uv run python scripts/seed_db.py --reset
     DATABASE_URL=postgresql://...rds... uv run python scripts/build_index.py
     ```
     Run records, credits, audit and LangGraph checkpoint tables are created automatically when
     the API starts (`Base.metadata.create_all` + `PostgresSaver.setup()`).
   - **Copy everything from Neon** (keeps history):
     ```bash
     pg_dump "$NEON_URL" --no-owner --no-acl -Fc -f telcoresolve.dump
     pg_restore --no-owner --no-acl -d "$RDS_URL" telcoresolve.dump
     ```
4. New `DATABASE_URL` = `postgresql://USER:PASS@<rds-endpoint>:5432/<db>?sslmode=require`.

### Step 3 — Secrets Manager
```bash
aws secretsmanager create-secret --name telcoresolve/GROQ_API_KEY --secret-string '...'
aws secretsmanager create-secret --name telcoresolve/JINA_API_KEY --secret-string '...'
aws secretsmanager create-secret --name telcoresolve/DATABASE_URL --secret-string '...'
aws secretsmanager create-secret --name telcoresolve/API_KEY --secret-string "$(openssl rand -hex 24)"
```
(Type values in your own terminal, never in chat. Add `--tags Key=project,Value=telcoresolve`.)
Create an **instance role** for App Runner with `secretsmanager:GetSecretValue` on
`arn:aws:secretsmanager:ap-southeast-1:<account>:secret:telcoresolve/*`.

### Step 4 — App Runner: API service
Console: App Runner → Create service →
- Source: **Container registry → Amazon ECR**, image `telcoresolve:latest`, ECR access role
  (App Runner can create it), **Deployment trigger: Automatic** (redeploys on every push to ECR).
- Port: **8000**. Start command: leave empty (image runs `sh start.sh` → API).
- Environment: secrets from Secrets Manager for `GROQ_API_KEY`, `JINA_API_KEY`, `DATABASE_URL`,
  `API_KEY`; plain `DEMO_MODE=true` (false outside demos).
- Instance: 1 vCPU / 2 GB is comfortable (0.25 vCPU / 0.5 GB is the floor; the API uses ~250–350 MB).
- Health check: HTTP, path `/health`.
- Networking: if RDS → outgoing traffic via a **VPC connector** in the RDS VPC (private subnets,
  security group allowed by `rds-telcoresolve`). Note: with a VPC connector, outbound internet
  (Groq/Jina) needs a NAT gateway (which costs money) — **this is the main reason to keep Neon
  for a free/cheap demo.** With Neon, use the default public networking.
- Instance role: the one from Step 3.

Verify: `https://<api-id>.ap-southeast-1.awsapprunner.com/health`.

### Step 5 — App Runner: console service
Same image, second service:
- Port **8000** (start.sh uses `$PORT`, default 8000 — App Runner routes to the configured port).
- Env: `APP_ROLE=console`, `API_URL=https://<api service URL>` (no trailing slash),
  `API_KEY` = same secret as the API.
- Health check: TCP (Streamlit serves `/` HTML; HTTP path `/` also works).
- No database or LLM secrets needed.

### Step 6 — ECS Fargate alternative (if App Runner is unavailable or you want ECS)
- ECS cluster (Fargate) → 2 task definitions from the same ECR image (API; console with
  `APP_ROLE=console`), secrets via `secrets` → Secrets Manager ARNs, `awslogs` log driver.
- An Application Load Balancer with two target groups (API health check `/health`) or path/host rules.
- Services in public subnets with public IP (or private + NAT). More moving parts than App Runner.

### Step 7 — CI/CD: GitHub Actions → ECR with OIDC (no stored AWS keys)
1. IAM → Identity providers → add `token.actions.githubusercontent.com` (audience `sts.amazonaws.com`).
2. IAM role `github-telcoresolve-deploy`, trust policy restricted to this repo + main branch:
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [{
       "Effect": "Allow",
       "Principal": {"Federated": "arn:aws:iam::<ACCOUNT_ID>:oidc-provider/token.actions.githubusercontent.com"},
       "Action": "sts:AssumeRoleWithWebIdentity",
       "Condition": {
         "StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com"},
         "StringLike": {"token.actions.githubusercontent.com:sub": "repo:Intrapreneur78078/telcoresolve:ref:refs/heads/main"}
       }
     }]
   }
   ```
   Permissions: ECR push to the `telcoresolve` repository only (`ecr:GetAuthorizationToken`,
   `ecr:BatchCheckLayerAvailability`, `ecr:InitiateLayerUpload`, `ecr:UploadLayerPart`,
   `ecr:CompleteLayerUpload`, `ecr:PutImage`, `ecr:BatchGetImage`).
3. Add a job to `.github/workflows/ci.yml` (runs only after tests pass, only on main):
   ```yaml
     deploy:
       needs: test
       if: github.ref == 'refs/heads/main' && github.event_name == 'push'
       runs-on: ubuntu-latest
       permissions:
         id-token: write
         contents: read
       steps:
         - uses: actions/checkout@v4
         - uses: aws-actions/configure-aws-credentials@v4
           with:
             role-to-assume: arn:aws:iam::<ACCOUNT_ID>:role/github-telcoresolve-deploy
             aws-region: ap-southeast-1
         - id: ecr
           uses: aws-actions/amazon-ecr-login@v2
         - run: |
             IMAGE=${{ steps.ecr.outputs.registry }}/telcoresolve
             docker build -t $IMAGE:${{ github.sha }} -t $IMAGE:latest .
             docker push $IMAGE:${{ github.sha }}
             docker push $IMAGE:latest
   ```
   App Runner's automatic deployment picks up the new `latest` image. Tagging with the commit SHA
   gives an easy rollback target.

### Step 8 — Observability
- App Runner sends stdout/stderr to **CloudWatch Logs** automatically (the API logs every request
  with status and milliseconds).
- Add CloudWatch alarms: 5xx count on the API, health check failures.
- Optional: a metric filter on `"DEMO RESET"` and on `"failed"` runs.

---

## B3. Verification checklist (either path)

1. `GET /health` → `{"status":"ok","db":true}`
2. `GET /docs` loads
3. Console loads (wait ~1 min on first load if the service was idle)
4. History → Demo tools → Reset demo (if you want fresh samples)
5. Resolve **Cox "internet out for 28 hours"** → credit $2.67, automatic, Done
6. Resolve **Sprint "$15 late payment"** → waiting for approval → Approvals → enter name → Approve →
   Done; History shows your name
7. Resolve the same complaint again → "already handled"
8. Write your own: "You double charged me. Fix it or I'm calling my lawyer." + `ACC-0001` →
   supervisor, no amount
9. Check logs show the requests; check no secrets appear in logs

## B4. Rollback

- App Runner: Deployments → redeploy a previous image tag (commit SHA), or switch back to Render
  (Render services stay untouched until deleted).
- EC2: `git checkout <previous-commit> && docker compose -f docker-compose.aws.yml up -d --build`.
- Database: the Neon database is unchanged unless you migrated with writes; keep it until AWS is verified.

## B5. Teardown after the demo (avoid surprise bills)

- App Runner services (or ECS services, ALB, task definitions), ECR repository images,
  RDS instance (**+ final snapshot only if needed; snapshots also cost**), NAT gateways (expensive),
  Secrets Manager secrets, CloudWatch log groups, EC2 instance + its EBS volume + Elastic IP,
  IAM roles created for this project.
- Use **Resource Groups → Tag Editor** filtered by `project=telcoresolve` to find everything.
- Check the Billing console the next day.

---

# PART C — GOOD FIRST TASKS FOR THE TEAMMATE (each = one PR)

| Task | Acceptance criteria |
|---|---|
| AWS deployment (Part B) | Checklist B3 passes on AWS; `docker-compose.aws.yml` or App Runner notes committed; HANDOFF.md updated |
| CI/CD to ECR via OIDC | Push to main builds + pushes image with SHA tag; no AWS keys stored in GitHub |
| Held-out evaluation set | 20 NEW real complaints from `data/complaints_sample.jsonl`, labelled with expected outcomes **before** running; e2e eval on them; results + findings in `evals/results/` and LEARNING.md |
| "Credited line" fix | A bill line credited once cannot be credited again by a different complaint; tests added; answer key still 25/25 |
| Monitoring | CloudWatch alarm on 5xx / health; or a metrics endpoint (runs/day, approvals, tokens) |

When in doubt, ask Claude to explain the relevant section above, then read the matching part of
`LEARNING.md`, then the code.
