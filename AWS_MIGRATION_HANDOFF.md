# TelcoResolve: AWS migration handoff (for the original coding assistant)

Date: Dec 2026. Written by a different AI assistant that helped the user (Sanshubh) deploy TelcoResolve to AWS by hand. Read this before touching `CLAUDE.md`, `HANDOFF.md`, or the deploy files.

## 1. Summary

- **No application code was changed.** Nothing under `app/`, `console/`, `prompts/`, `data/`, `knowledge/`, `tests/` or `evals/` was edited.
- The same Docker image (built from the repo's `Dockerfile`) now also runs on **AWS EC2** in Singapore, started with a new Compose file.
- The database stays on **Neon**. Render is still running and is the fallback until the project evaluation is over.
- The only new artifact is `docker-compose.aws.yml`. It currently exists only on the EC2 server (`~/telcoresolve/`) and is **not yet committed to the repo**.

## 2. What is deployed now

| Item | Value |
|---|---|
| Region | ap-southeast-1 (Singapore), next to Neon |
| Compute | One EC2 instance, `t3.small`, Amazon Linux 2023, 20 GiB gp3, name/tag `telcoresolve` |
| Access | EC2 Instance Connect from the browser (no key pair) |
| Security group | Inbound 22 (anywhere, needed by Instance Connect) and 8501 (anywhere, the console). Port 8000 is published by Compose but not opened in the security group. |
| Runtime | Docker plus the Compose plugin, installed by hand. Buildx v0.19.3 also installed by hand. |
| App | Repo cloned to `~/telcoresolve`; run with `docker compose -f docker-compose.aws.yml up -d --build` |
| Database | The existing Neon Postgres, using the **direct** `DATABASE_URL` (not the pooler URL). It is **shared with the Render deployment**, so "Reset demo" affects both. |
| LLM / embeddings | The user's **own** Groq and Jina keys (separate free-tier limits from the friend's keys on Render) |
| Secrets | `.env` on the server (`chmod 600`) with exactly: `GROQ_API_KEY`, `JINA_API_KEY`, `DATABASE_URL`, `API_KEY`, `DEMO_MODE=true`. `API_KEY` was generated fresh with `openssl rand -hex 24`. |
| Verified | `curl localhost:8000/health` returns `{"status":"ok","db":true,"version":"0.1.0"}`. The console loads at `http://<public-ip>:8501`. |

The user reported the console opens in the browser. A full run of the four section-B3 checks was still pending when this was written.

## 3. `docker-compose.aws.yml` (as running on the server)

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
      API_URL: http://api:8000
      API_KEY: ${API_KEY}
    ports: ["8501:8501"]
    restart: unless-stopped
```

The console reaches the API over the Compose network at `http://api:8000`, so port 8000 does not need to be public.

## 4. Corrections needed in the existing `CLAUDE.md`

1. **App Runner is closed to new AWS customers** (since April 30, 2026). Part B "Path 2" cannot be followed on a new account. AWS points to ECS Express Mode as the replacement. Please re-verify against current AWS docs, then rewrite Path 2 around ECR plus ECS Express Mode or Fargate.
2. **Buildx was too old.** On Amazon Linux 2023, `docker compose up --build` failed with "compose build requires buildx 0.17.0 or later". Fix used:
   ```bash
   sudo mkdir -p /usr/local/lib/docker/cli-plugins
   sudo curl -SL https://github.com/docker/buildx/releases/download/v0.19.3/buildx-v0.19.3.linux-amd64 -o /usr/local/lib/docker/cli-plugins/docker-buildx
   sudo chmod +x /usr/local/lib/docker/cli-plugins/docker-buildx
   ```
   Add this to the Path 1 setup steps.
3. **Security group note.** The browser-based EC2 Instance Connect needs SSH open to the internet. "SSH from my IP only" blocks it unless the user connects another way.
4. **`DATABASE_URL`.** Document that the direct (non-pooler) Neon URL is the one to use. The pooled URL was not tried.
5. **Failure modes hit during setup** (useful troubleshooting entries):
   - `.env` was saved as `.env.save` (nano closed without a normal save), so Compose had no `.env`.
   - `.env` still contained placeholder text (`DATABASE_URL=the neon url from your friend`). The API crashed at startup with `sqlalchemy.exc.ArgumentError: Could not parse SQLAlchemy URL`. A quick check that prints names and value lengths without revealing secrets: `awk -F= '{print $1, length($0)-length($1)-1}' .env`.
   - The Compose file was created in `~` instead of the repo folder.
6. **Startup validation idea (optional).** Failing fast with a clear message when `DATABASE_URL` is not a valid URL would have saved debugging time. `app/config.py` already refuses to start on missing secrets, but a malformed or placeholder value gets through to SQLAlchemy.

## 5. Open items for the user and for you

- Commit `docker-compose.aws.yml` to the repo through the repo's normal workflow (branch, PR, CI green). Do not push directly to `main`. The user does not currently have it in git.
- Update `HANDOFF.md` and `CLAUDE.md` with the corrections in section 4.
- Attach an **Elastic IP** to the instance so the public address does not change on restart (not confirmed done).
- Keep Render running and the EC2 instance up until the evaluation is finished.

## 6. After the evaluation: teardown

1. Terminate the EC2 instance (terminate, not stop) and confirm the 20 GiB volume is gone.
2. Release the Elastic IP.
3. Ask the Neon project owner to rotate the `neondb_owner` password. It was shared over chat, and Render's env var then needs updating.
4. Optionally revoke the user's own Groq and Jina keys.
5. Check AWS Billing a day later.

## 7. Notes on constraints

- AWS free plan: new accounts get credits and a limited plan period, and some services are restricted. Check current terms before assuming a service is free.
- Never commit `.env` or paste secrets into chat. The repo already git-ignores `.env`.
- Mocked account data, the 25-case answer key, and all eval results are unchanged by this migration.
