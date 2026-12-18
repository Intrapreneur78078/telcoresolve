# Deployment handoff

## Services
| Service | What | Where |
|---|---|---|
| Database | Postgres + pgvector: billing tables, knowledge index, run records, LangGraph checkpoints | Neon (free, Singapore) |
| API | FastAPI (`app.api.main:app_factory`), runs the agent | AWS EC2 (Docker Compose); Render web service as fallback |
| Console | Streamlit review UI, talks only to the API | Same image, `APP_ROLE=console`, on EC2 and on Render |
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

## Deploy on AWS EC2 (live demo)
Live console: **http://52.77.35.83:8501** (Elastic IP, plain `http`, no HTTPS).

| Item | Value |
|---|---|
| Region | `ap-southeast-1` (Singapore), next to Neon |
| Instance | One EC2 `t3.small`, Amazon Linux 2023, 20 GiB gp3, tag `telcoresolve` |
| Access | EC2 Instance Connect from the browser (no key pair) |
| Security group | 22 (Instance Connect) and 8501 (console). Port 8000 is not opened: the console reaches the API over the Compose network at `http://api:8000` |
| Runtime | Docker, Compose plugin, Buildx v0.19.3 |
| App | Repo cloned to `~/telcoresolve`, started with `docker-compose.aws.yml` |
| Database | The same Neon database as Render, direct (non-pooler) URL |

### Setup
```bash
sudo dnf update -y && sudo dnf install -y docker git
sudo systemctl enable --now docker
sudo usermod -aG docker ec2-user && newgrp docker
sudo mkdir -p /usr/local/lib/docker/cli-plugins
sudo curl -SL https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64 \
  -o /usr/local/lib/docker/cli-plugins/docker-compose
# Amazon Linux 2023's buildx is too old for compose build (needs 0.17+)
sudo curl -SL https://github.com/docker/buildx/releases/download/v0.19.3/buildx-v0.19.3.linux-amd64 \
  -o /usr/local/lib/docker/cli-plugins/docker-buildx
sudo chmod +x /usr/local/lib/docker/cli-plugins/docker-*

git clone https://github.com/Intrapreneur78078/telcoresolve.git && cd telcoresolve
nano .env        # GROQ_API_KEY, JINA_API_KEY, DATABASE_URL, API_KEY, DEMO_MODE=true
chmod 600 .env
docker compose -f docker-compose.aws.yml up -d --build
curl http://localhost:8000/health   # {"status":"ok","db":true,"version":"0.1.0"}
```
Generate `API_KEY` with `openssl rand -hex 24`. Check `.env` without printing secrets:
`awk -F= '{print $1, length($0)-length($1)-1}' .env`

Update after a new commit: `git pull && docker compose -f docker-compose.aws.yml up -d --build`

### Troubleshooting (all hit once during setup)
| Symptom | Cause | Fix |
|---|---|---|
| `compose build requires buildx 0.17.0 or later` | Old buildx | Install buildx v0.19.3 (above) |
| Compose finds no `.env` | nano saved it as `.env.save`, or it is in `~` | `mv .env.save .env`, keep it in the repo folder |
| `Could not parse SQLAlchemy URL` | `DATABASE_URL` still holds placeholder text | Paste the real Neon URL; check with the `awk` line |
| `no configuration file provided` | Compose file not in the repo folder | `cd ~/telcoresolve` and pass `-f docker-compose.aws.yml` |

### Shared database
EC2 and Render use the same Neon database: **Reset demo on either clears runs for both**, and a
complaint handled on one shows as already handled on the other.

### Teardown after the evaluation
1. Terminate the instance (not stop) and check the volume is gone.
2. Release the Elastic IP (an unattached one is billed).
3. Rotate the Neon `neondb_owner` password and update `DATABASE_URL` on Render.
4. Optionally revoke the Groq and Jina keys used on EC2; check AWS Billing a day later.

## Production-style AWS (not built)
App Runner is closed to new AWS customers since 30 April 2026. The production path is the same
image in ECR, run as two ECS Express Mode (Fargate) services, with secrets in Secrets Manager and
Neon or RDS Postgres 16 + pgvector. No application code needs to change. Optional: Groq ->
Bedrock by replacing `app/llm/groq.py` (same `structured()` method).

## Known limitations
- A complaint arriving twice at exactly the same moment could start two runs (the duplicate
  check is not a database lock). Fine for demo traffic.
- Runs are synchronous (10-20 s). Heavy traffic would need a job queue.
- Free tiers: Groq tokens/minute and per day; Jina free token allowance.
