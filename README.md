# TelcoResolve

> ## 🔴 Live demo (AWS EC2)
> **http://52.77.35.83:8501**
>
> - Use plain **`http://`**. The demo has no HTTPS, so if your browser upgrades the link to `https://` and times out, retype it with `http`.
> - The first page load can take up to a minute. Each complaint takes about 16 seconds to resolve.
> - Try the sample complaints under **Resolve a complaint**, then open **Approvals** to approve a credit over $10.
> - This is a temporary link for the project evaluation and will be taken down afterwards.

An agentic AI workflow that resolves **real US telecom billing complaints**. It reads a
customer's message, checks their account, applies the company's billing policy, finds the
relevant FCC rules, drafts a reply with citations, verifies it, and **waits for a human to
approve any credit above $10**.

```
complaint ─► understand (LLM) ─► account tools ─► policy engine (code) ─► knowledge (hybrid RAG + rerank)
          ─► draft reply (LLM) ─► 7 hallucination/safety checks ─► [redraft once] ─► route
          ─► auto (≤ $10, no money)  or  human review (> $10, legal threats, failed checks) ─► execute ─► audit
```

## What makes it production-grade
| Requirement | How |
|---|---|
| Interprets a business request | LLM turns a messy tweet into a structured `Understanding` (issue type, clean search query, amount, legal flag); strict JSON schema |
| Multi-step reasoning | LangGraph state machine, 10 steps, every path tested |
| Enterprise knowledge | Real eCFR regulations + FCC guides + internal policy; hybrid search (pgvector + full-text), RRF, Jina reranker; policy section fetched directly by label |
| Tools / APIs | Read-only billing tools (account, bills, outages, payments); Groq and Jina APIs |
| Structured output | Pydantic models everywhere; Groq strict schema mode |
| Human-in-the-loop | LangGraph `interrupt()` + Postgres checkpointer (survives restarts); reviewer name recorded; edits re-checked |
| Hallucination checks | Citations must exist; credit must equal the policy engine's; every $ figure must come from evidence; no false promises; no PII |
| Evaluation | Retrieval eval (4 modes), classification eval (prompt v1 → v2: 84% → 96%), end-to-end eval with safety metrics |
| Failure handling | Retries with back-off, Groq `retry-after`, model fallback, token budget, graceful search degradation, safe "failed → human" |
| Deployment | Docker, GitHub Actions CI, Render blueprint, AWS EC2 (Docker Compose), Neon Postgres |

**Money safety:** the LLM never decides amounts. A deterministic policy engine computes every
credit from account data; the LLM only explains it, and code checks the explanation.

## Results (25 real complaints, real agent: Groq + Jina + Neon)
| Metric | Result |
|---|---|
| **Over-credit cases** (more money than policy allows) | **0** |
| **Missed human reviews** (needed a person, went automatic) | **0** |
| Credit amount exact to the cent | 100% |
| Approval level correct | 100% |
| Action correct | 96% (1 miss: a Netflix price rant asked for account details instead of no action, $0) |
| Issue type correct | 96% |
| Hallucination checks passed on first draft | 100% |
| Failed runs | 0 |
| Average cost / time per complaint | ~2,750 Groq tokens, ~16 s (free tier) |

Component evals: query rewriting raised retrieval hit@5 from 0.70 to 0.80; prompt v2 raised
classification from 84% to 96%; the policy engine reproduces the 25-case answer key exactly.

## Data (real where it can be)
- **Complaints:** real tweets to US telecom support accounts (Customer Support on Twitter, CC BY-NC-SA).
- **Knowledge:** 47 CFR 64.2401, 76.309, 76.1619 (eCFR API) and FCC consumer guides (public domain).
- **Policy:** an illustrative internal resolution policy, written for this project, labelled as such.
- **Accounts/bills:** mocked (no public source exists), each built to match one real complaint.

## Run locally
```
uv sync
copy .env.example .env          # fill GROQ_API_KEY, JINA_API_KEY, DATABASE_URL (Neon)
uv run python scripts/seed_db.py --reset
uv run python scripts/build_index.py
uv run uvicorn app.api.main:app_factory --factory --port 8000     # terminal 1
uv run streamlit run console/app.py                               # terminal 2
```
Tests: `uv run pytest -q` · Evals: `uv run python -m evals.retrieval_eval`,
`uv run python -m evals.understand_eval`, `uv run python -m evals.e2e_eval`

## Deploy on AWS EC2
The live demo above runs on a single AWS EC2 instance (Singapore, `ap-southeast-1`) using the
same Docker image and Docker Compose (`docker-compose.aws.yml`). No application code changes:
the database stays on Neon, and the API and console run as two containers on the same host.

1. Launch an EC2 instance (Amazon Linux 2023, `t3.small`, 20 GiB disk) in `ap-southeast-1`,
   next to Neon. Open port 8501 (console) and port 22 (SSH / EC2 Instance Connect) in its security group.
2. Install Docker, git, the Docker Compose plugin and buildx 0.17 or newer.
3. Clone this repo and create `.env` with `GROQ_API_KEY`, `JINA_API_KEY`, `DATABASE_URL`,
   `API_KEY` and `DEMO_MODE=true`. Use the direct (non-pooler) Neon URL.
4. Start it:
   ```
   docker compose -f docker-compose.aws.yml up -d --build
   curl http://localhost:8000/health
   ```
5. Open `http://<public-ip>:8501` for the console.

The console reaches the API inside the Compose network at `http://api:8000`, so port 8000
does not need to be public. If the Neon database is shared with another deployment, "Reset demo"
clears runs for both. Setup details and troubleshooting are in `AWS_MIGRATION_HANDOFF.md`.

See `LEARNING.md` for every design decision and lesson, and `HANDOFF.md` for deployment.
The AWS EC2 notes are in `AWS_MIGRATION_HANDOFF.md`.
