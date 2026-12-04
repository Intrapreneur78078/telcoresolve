# Deployment handoff

## Services
| Service | What | Where |
|---|---|---|
| Database | Postgres + pgvector: billing tables, knowledge index, run records, LangGraph checkpoints | Neon (free, Singapore) |
| API | FastAPI (`app.api.main:app_factory`), runs the agent | Render web service (Docker) |
| Console | Streamlit review UI, talks only to the API | Render web service (same image, other command) |
| LLM | Groq: `openai/gpt-oss-120b`, fallback `openai/gpt-oss-20b` | Groq API |
| Embeddings / rerank | Jina `jina-embeddings-v3`, `jina-reranker-v2-base-multilingual` | Jina API |

## Secrets (never in git)
`GROQ_API_KEY`, `JINA_API_KEY`, `DATABASE_URL` (Neon connection string), `API_KEY`
(protects write endpoints; the console sends the same value). Everything else has defaults
in `app/config.py` and can be overridden with environment variables of the same name.

## First-time database setup (run once from a laptop with .env)
```
uv run python scripts/seed_db.py --reset     # billing tables + 21 mock accounts
uv run python scripts/build_index.py         # 83 knowledge chunks, ~10K Jina tokens
```
Run records, credits, tickets, audit and checkpoint tables are created automatically when
the API starts.

## Deploy on Render (free)
1. Render dashboard -> New -> Blueprint -> pick this GitHub repo (`render.yaml` is read).
2. Fill the `sync: false` values: GROQ_API_KEY, JINA_API_KEY, DATABASE_URL for the API;
   API_URL for the console = the API's URL (e.g. `https://telcoresolve-api.onrender.com`).
3. After the API is live, set the console's API_URL (it cannot be known before the API exists;
   a Blueprint may skip an empty value). Check the console also has API_KEY (same value as the API).
4. Deploy. Check `https://<api>/health` -> `{"status":"ok","db":true}` and `/docs`.
Free services sleep after 15 minutes idle; the first request takes about a minute.
Open both URLs a few minutes before a demo.

## Memory
The API process uses roughly 250-350 MB (no local ML models: embeddings and reranking are
API calls), inside Render's 512 MB free limit.

## Moving to AWS later (only if needed)
- Same Docker image -> ECS Fargate or App Runner (two services, same image, two commands).
- Neon -> RDS Postgres 16 with the `vector` extension (`pg_dump` / `pg_restore`), change
  DATABASE_URL.
- Secrets -> AWS Secrets Manager / SSM, exposed as the same environment variable names.
- Optional: Groq -> Bedrock by replacing `app/llm/groq.py` (same `structured()` method).
No application code needs to change for the first three.

## Known limitations
- A complaint arriving twice at exactly the same moment could start two runs (the duplicate
  check is not a database lock). Fine for demo traffic.
- Runs are synchronous (10-20 s). Heavy traffic would need a job queue.
- Free tiers: Groq tokens/minute and per day; Jina free token allowance.
