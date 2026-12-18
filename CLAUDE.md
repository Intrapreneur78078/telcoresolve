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

## B0. Current status (Dec 2026)

- **Path 1 is DONE and live**: one EC2 `t3.small` (Amazon Linux 2023, 20 GiB gp3, Singapore
  `ap-southeast-1`, tag `telcoresolve`) runs both containers with `docker-compose.aws.yml`
  (currently only on the EC2 server; commit it via branch + PR). Console at `http://<public-ip>:8501`; API on the internal Compose network.
- **Database: still Neon, shared with Render.** Both deployments use the same Neon database, so
  **"Reset demo" on either one clears runs for both**, and a complaint handled on one shows as
  "already handled" on the other.
- **Render stays running** as the fallback until the evaluation is over.
- The EC2 deployment uses the teammate's **own** Groq and Jina keys (separate free-tier limits).
- No application code was changed for the migration; only `docker-compose.aws.yml` was added.
- Still to do: attach an **Elastic IP**, tighten SSH to the EC2 Instance Connect prefix list (B1 step 1),
  commit `docker-compose.aws.yml` via PR, run the full B3 checklist.

## B0.1 Principles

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

| | Path 1: EC2 + docker compose (LIVE) | Path 2: ECR + ECS Express Mode + RDS/Neon |
|---|---|---|
| Effort | ~2–3 hours | ~half a day |
| Cost | Cheapest (free-tier/credit eligible instance) | Fargate + load balancer (+ RDS) are usually NOT free |
| Ops | You manage one VM | Managed, autoscaling, cloud-native |
| Best for | Demo week on free credits | Showing production-style AWS architecture |

---

## B1. Path 1 — single EC2 instance with docker compose (LIVE; how it was done)

### 1. Launch the instance
- EC2 → Launch instance in **ap-southeast-1**: Amazon Linux 2023, **`t3.small`** (2 GB RAM; a
  1 GB instance needs swap, see step 2), 20 GiB gp3, tag `project=telcoresolve`.
- Access: **EC2 Instance Connect from the browser** (no key pair needed).
- Security group inbound:
  | Port | Source | Why |
  |---|---|---|
  | 22 | **prefix list `com.amazonaws.ap-southeast-1.ec2-instance-connect`** | Browser-based Instance Connect. Do NOT use 0.0.0.0/0, and "My IP" blocks the browser client. |
  | 8501 | 0.0.0.0/0 (demo) | Streamlit console |
  | 8000 | **not opened** | The console reaches the API over the Compose network (`http://api:8000`); open it only if someone must call the API or `/docs` from outside |
- After launch: **allocate an Elastic IP and associate it** with the instance, so the public address
  survives stop/start (an unassociated Elastic IP is billed; release it at teardown).

### 2. Install Docker, Compose and a recent Buildx
```bash
sudo dnf update -y
sudo dnf install -y docker git
sudo systemctl enable --now docker
sudo usermod -aG docker ec2-user && newgrp docker

sudo mkdir -p /usr/local/lib/docker/cli-plugins
# Compose plugin
sudo curl -SL https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64 \
  -o /usr/local/lib/docker/cli-plugins/docker-compose
sudo chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
# Buildx: Amazon Linux 2023's buildx was too old ("compose build requires buildx 0.17.0 or later")
sudo curl -SL https://github.com/docker/buildx/releases/download/v0.19.3/buildx-v0.19.3.linux-amd64 \
  -o /usr/local/lib/docker/cli-plugins/docker-buildx
sudo chmod +x /usr/local/lib/docker/cli-plugins/docker-buildx
docker compose version && docker buildx version

# Only on 1 GB instances: 2 GB swap so the image build does not run out of memory
# sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && sudo swapon /swapfile
# echo '/swapfile swap swap defaults 0 0' | sudo tee -a /etc/fstab
```

### 3. Get the code and write `.env` IN THE REPO FOLDER
```bash
git clone https://github.com/Intrapreneur78078/telcoresolve.git
cd ~/telcoresolve                 # .env and the compose file must be here, not in ~
nano .env                         # save with Ctrl+O, Enter, then Ctrl+X
chmod 600 .env
```
`.env` contains exactly: `GROQ_API_KEY`, `JINA_API_KEY`, `DATABASE_URL`, `API_KEY`, `DEMO_MODE=true`.
- `DATABASE_URL`: the **direct** Neon connection string (not the `-pooler` host). The pooled URL has
  not been tested with the LangGraph checkpointer.
- `API_KEY`: generate one: `openssl rand -hex 24`.

Check `.env` WITHOUT printing secrets (names and value lengths only):
```bash
ls -la ~/telcoresolve/.env                       # must exist (not .env.save)
awk -F= '{print $1, length($0)-length($1)-1}' .env
```
A value length like 33 for `DATABASE_URL` usually means placeholder text, not a real URL.

### 4. `docker-compose.aws.yml` (commit it to the repo via branch + PR)
```yaml
services:
  api:
    build: .
    image: telcoresolve:latest
    env_file: .env
    environment:
      PORT: "8000"
    ports: ["8000:8000"]          # published on the host; NOT opened in the security group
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
      API_URL: http://api:8000          # Compose network name, not localhost
      API_KEY: ${API_KEY}                # read from .env by compose
    ports: ["8501:8501"]
    restart: unless-stopped
```
The console gets only `API_URL` and `API_KEY`; it never sees the database or LLM keys.

### 5. Run and verify
```bash
cd ~/telcoresolve
docker compose -f docker-compose.aws.yml up -d --build
docker compose -f docker-compose.aws.yml ps
curl http://localhost:8000/health          # {"status":"ok","db":true,"version":"0.1.0"}
docker compose -f docker-compose.aws.yml logs --tail 50 api
```
Open `http://<elastic-ip>:8501`.

### 6. Troubleshooting (all of these happened once)
| Symptom | Cause | Fix |
|---|---|---|
| `compose build requires buildx 0.17.0 or later` | Old buildx on Amazon Linux 2023 | Install buildx v0.19.3 (step 2) |
| Compose says `.env` not found / API gets no keys | nano exited without a normal save and wrote `.env.save`, or `.env` is in `~` | `mv .env.save .env`; keep `.env` in `~/telcoresolve` |
| `sqlalchemy.exc.ArgumentError: Could not parse SQLAlchemy URL` | `DATABASE_URL` still holds placeholder text | Paste the real Neon URL; check with the `awk` line |
| `no configuration file provided` | Compose file created in `~` instead of the repo folder | `cd ~/telcoresolve` and use `-f docker-compose.aws.yml` |
| Browser Instance Connect fails | SSH not allowed from the Instance Connect range | Allow port 22 from the `ec2-instance-connect` prefix list |
| Public IP changed after stop/start | No Elastic IP | Associate an Elastic IP |

### 7. Hardening (optional)
- HTTPS: **Caddy** in front with a domain (automatic Let's Encrypt), then close 8501 to the world.
- Logs to CloudWatch: `logging: driver: awslogs` per service + an instance role allowed to write logs.

### 8. Update after a new commit
```bash
cd ~/telcoresolve && git pull && docker compose -f docker-compose.aws.yml up -d --build
```

## B2. Path 2 — ECR + ECS Express Mode (+ RDS or Neon) (production-style, NOT built yet)

> **App Runner is closed to new AWS customers since 30 April 2026** (existing customers can keep
> using it). AWS recommends **Amazon ECS Express Mode** instead: you give it a container image, a
> task execution role and an infrastructure role, and it creates a Fargate service with an HTTPS
> URL, an Application Load Balancer, auto scaling, monitoring and networking. Express Mode itself
> is free; you pay for Fargate, the load balancer, CloudWatch and data transfer. Express services
> with the same networking configuration can share one load balancer. Verify commands against the
> current AWS docs before running them; this capability is new.

### Architecture
```
GitHub Actions ──(OIDC role)──► ECR image ──► ECS Express service "telcoresolve-api"      (port 8000, /health)
                                          └─► ECS Express service "telcoresolve-console"  (APP_ROLE=console)
Secrets Manager ──► secrets in the task (GROQ_API_KEY, JINA_API_KEY, DATABASE_URL, API_KEY)
Database: keep Neon (simplest)  or  RDS Postgres 16 + pgvector in the same VPC
CloudWatch Logs ◄── both services
```

### Step 1 — ECR repository and image
```bash
export AWS_REGION=ap-southeast-1
export ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
aws ecr create-repository --repository-name telcoresolve --region $AWS_REGION \
  --image-scanning-configuration scanOnPush=true --tags Key=project,Value=telcoresolve
aws ecr get-login-password --region $AWS_REGION | \
  docker login --username AWS --password-stdin $ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com
docker build --platform linux/amd64 -t telcoresolve:latest .
docker tag telcoresolve:latest $ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/telcoresolve:latest
docker push $ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com/telcoresolve:latest
```
The image is x86_64 (`linux/amd64`). Run the services on x86_64, or build an ARM64 image if you
choose ARM64 (`--cpu-architecture`).

### Step 2 — Database
- **Keep Neon** (recommended for the demo): reuse the direct `DATABASE_URL`; nothing to migrate.
- **Or RDS Postgres 16** (private, same VPC as the services): `CREATE EXTENSION IF NOT EXISTS vector;`
  then either rebuild (`seed_db.py --reset` + `build_index.py` with the RDS `DATABASE_URL`) or copy
  (`pg_dump --no-owner --no-acl -Fc` from Neon → `pg_restore --no-owner --no-acl` into RDS).
  The agent's own tables and LangGraph checkpoint tables are created when the API starts.

### Step 3 — Secrets
```bash
aws secretsmanager create-secret --name telcoresolve/GROQ_API_KEY --secret-string '...'
aws secretsmanager create-secret --name telcoresolve/JINA_API_KEY --secret-string '...'
aws secretsmanager create-secret --name telcoresolve/DATABASE_URL --secret-string '...'
aws secretsmanager create-secret --name telcoresolve/API_KEY --secret-string "$(openssl rand -hex 24)"
```
Type values in your own terminal only.

### Step 4 — IAM roles (from the AWS Express Mode tutorial)
```bash
aws iam create-role --role-name ecsTaskExecutionRole --assume-role-policy-document '{
  "Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"ecs-tasks.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
aws iam create-role --role-name ecsInfrastructureRoleForExpressServices --assume-role-policy-document '{
  "Version":"2012-10-17","Statement":[{"Sid":"AllowAccessInfrastructureForECSExpressServices","Effect":"Allow","Principal":{"Service":"ecs.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
aws iam attach-role-policy --role-name ecsTaskExecutionRole \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy
aws iam attach-role-policy --role-name ecsInfrastructureRoleForExpressServices \
  --policy-arn arn:aws:iam::aws:policy/service-role/AmazonECSInfrastructureRoleforExpressGatewayServices
```
Also give `ecsTaskExecutionRole` an inline policy allowing `secretsmanager:GetSecretValue` on
`arn:aws:secretsmanager:ap-southeast-1:<ACCOUNT_ID>:secret:telcoresolve/*` (the managed policy does
not cover your secrets). IAM is eventually consistent: if the first create fails with
"Unable to assume the service linked role", wait a minute and retry.

### Step 5 — The API service
```bash
REG=$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com
SM=arn:aws:secretsmanager:$AWS_REGION:$ACCOUNT_ID:secret
aws ecs create-express-gateway-service \
  --service-name telcoresolve-api \
  --execution-role-arn arn:aws:iam::$ACCOUNT_ID:role/ecsTaskExecutionRole \
  --infrastructure-role-arn arn:aws:iam::$ACCOUNT_ID:role/ecsInfrastructureRoleForExpressServices \
  --primary-container '{"image":"'$REG'/telcoresolve:latest","containerPort":8000,
     "environment":[{"name":"PORT","value":"8000"},{"name":"DEMO_MODE","value":"true"}],
     "secrets":[{"name":"GROQ_API_KEY","valueFrom":"'$SM':telcoresolve/GROQ_API_KEY"},
                {"name":"JINA_API_KEY","valueFrom":"'$SM':telcoresolve/JINA_API_KEY"},
                {"name":"DATABASE_URL","valueFrom":"'$SM':telcoresolve/DATABASE_URL"},
                {"name":"API_KEY","valueFrom":"'$SM':telcoresolve/API_KEY"}]}' \
  --cpu 1 --memory 2 \
  --health-check-path "/health" \
  --scaling-target '{"minTaskCount":1,"maxTaskCount":2}' \
  --monitor-resources
```
- Set `--health-check-path /health` explicitly: the default path is `/ping`, which our API does not have.
- The `secrets` entry format (`name` + `valueFrom` with the secret ARN, which AWS may need with its
  random suffix) follows the usual ECS container-definition format; check the current
  `create-express-gateway-service` CLI reference before running.
- `--scaling-target` min 1 keeps cost down for a demo (the AWS tutorial uses min 3).
- The URL has the form `https://<service-name>.ecs.<region>.on.aws/`; check it and the status with
  `aws ecs describe-express-gateway-service --service-arn <arn>`.
- With RDS: pass `--network-configuration` with private subnets and a security group RDS allows.

### Step 6 — The console service
Same image, second service: `--service-name telcoresolve-console`, `containerPort` 8000,
environment `APP_ROLE=console`, `PORT=8000`, `API_URL=https://<api service URL>` (no trailing slash),
secret `API_KEY` only, `--health-check-path "/"` (Streamlit serves HTML at `/`).

### Step 7 — CI/CD: GitHub Actions → ECR with OIDC (no stored AWS keys)
1. IAM → Identity providers → add `token.actions.githubusercontent.com` (audience `sts.amazonaws.com`).
2. Role `github-telcoresolve-deploy`, trust restricted to this repo's main branch:
   ```json
   {"Version":"2012-10-17","Statement":[{"Effect":"Allow",
     "Principal":{"Federated":"arn:aws:iam::<ACCOUNT_ID>:oidc-provider/token.actions.githubusercontent.com"},
     "Action":"sts:AssumeRoleWithWebIdentity",
     "Condition":{"StringEquals":{"token.actions.githubusercontent.com:aud":"sts.amazonaws.com"},
                  "StringLike":{"token.actions.githubusercontent.com:sub":"repo:Intrapreneur78078/telcoresolve:ref:refs/heads/main"}}}]}
   ```
   Permissions: push to the `telcoresolve` ECR repository only, plus
   `ecs:UpdateExpressGatewayService` on the two services if CI should roll them.
3. Job in `.github/workflows/ci.yml`, after tests, only on pushes to main:
   ```yaml
     deploy:
       needs: test
       if: github.ref == 'refs/heads/main' && github.event_name == 'push'
       runs-on: ubuntu-latest
       permissions: {id-token: write, contents: read}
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
             docker push $IMAGE:${{ github.sha }} && docker push $IMAGE:latest
   ```
   Then roll the services to the new image with `aws ecs update-express-gateway-service`
   (`--primary-container` with the SHA-tagged image). The SHA tag is also the rollback target.

### Step 8 — Observability
Logs go to CloudWatch Logs; add alarms on load-balancer 5xx and unhealthy targets.

## B3. Verification checklist (either path)

1. `GET /health` → `{"status":"ok","db":true}`
2. `GET /docs` loads
3. Console loads (wait ~1 min on first load if the service was idle)
4. History → Demo tools → Reset demo (if you want fresh samples). **Warning:** the database is
   shared with Render, so this also resets the Render deployment
5. Resolve **Cox "internet out for 28 hours"** → credit $2.67, automatic, Done
6. Resolve **Sprint "$15 late payment"** → waiting for approval → Approvals → enter name → Approve →
   Done; History shows your name
7. Resolve the same complaint again → "already handled"
8. Write your own: "You double charged me. Fix it or I'm calling my lawyer." + `ACC-0001` →
   supervisor, no amount
9. Check logs show the requests; check no secrets appear in logs

## B4. Rollback

- ECS Express Mode: update the service to the previous image tag (commit SHA), or switch back to
  Render (Render services stay untouched until deleted).
- EC2: `git checkout <previous-commit> && docker compose -f docker-compose.aws.yml up -d --build`.
- Database: the Neon database is unchanged unless you migrated with writes; keep it until AWS is verified.

## B5. Teardown after the evaluation (avoid surprise bills)

1. **EC2: terminate (not stop)** the instance and confirm its 20 GiB volume is deleted.
2. **Release the Elastic IP** (an unattached Elastic IP is billed).
3. Path 2 resources if created: ECS Express services (`aws ecs delete-express-gateway-service`),
   load balancers, ECR images, RDS instance (snapshots also cost), NAT gateways, Secrets Manager
   secrets, CloudWatch log groups, IAM roles for this project.
4. **Rotate the Neon `neondb_owner` password** (it was shared over chat), then update
   `DATABASE_URL` on Render (and anywhere else still running).
5. Optionally revoke the Groq and Jina keys used on EC2.
6. Find leftovers with **Resource Groups → Tag Editor** (`project=telcoresolve`); check Billing the next day.

# PART C — GOOD FIRST TASKS FOR THE TEAMMATE (each = one PR)

| Task | Acceptance criteria |
|---|---|
| AWS deployment, Path 1 (EC2) | DONE: live on EC2. Remaining: Elastic IP, SSH via prefix list, full B3 checklist |
| AWS deployment, Path 2 (ECS Express Mode) | Optional: B2 working end to end; notes in HANDOFF.md |
| CI/CD to ECR via OIDC | Push to main builds + pushes image with SHA tag; no AWS keys stored in GitHub |
| Held-out evaluation set | 20 NEW real complaints from `data/complaints_sample.jsonl`, labelled with expected outcomes **before** running; e2e eval on them; results + findings in `evals/results/` and LEARNING.md |
| "Credited line" fix | A bill line credited once cannot be credited again by a different complaint; tests added; answer key still 25/25 |
| Monitoring | CloudWatch alarm on 5xx / health; or a metrics endpoint (runs/day, approvals, tokens) |

When in doubt, ask Claude to explain the relevant section above, then read the matching part of
`LEARNING.md`, then the code.
