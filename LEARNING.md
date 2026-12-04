# TelcoResolve - Learning Notes

## Step 1: Project setup

**What we did**
- `pyproject.toml`: one file that describes the project (name, Python version, libraries).
- `.python-version`: pins Python 3.11 so every machine (laptop, Docker, Render) uses the same one.
- `uv`: installs libraries and creates the virtual environment (`.venv`).
- `uv.lock`: records the exact version of every library, so installs are identical everywhere.
- `.gitignore`: tells git which files never to upload (secrets, caches, the venv).
- `.env.example`: lists the secrets the app needs, with empty values. The real `.env` stays on your machine only.

**Why**
- Reproducible installs: "works on my machine" bugs mostly come from different library versions.
  The lock file removes that.
- Secrets safety: the repo is public. If an API key is pushed to GitHub, bots find it within
  minutes. `.gitignore` + `.env.example` makes leaking hard by default.

**Why not the alternatives**
- `pip` + `requirements.txt`: works, but has no real lock file, and resolving is slow. `uv` does
  install + venv + lock in one tool and is 10-100x faster.
- `conda`: heavy, and not needed because we have no compiled scientific stack.
- Putting keys directly in code: anyone reading the public repo gets your keys.
- Starting with all libraries at once: we add each library in the step that needs it, so you
  know why every dependency exists.

**Dev tools**
- `pytest`: runs tests. `ruff`: finds bugs/style problems and formats code. They are in a
  separate `dev` group because the deployed app does not need them.

**Mentor questions**
- Q: How do you make sure production uses the same versions as your laptop?
  A: `uv.lock` pins every version; Docker installs from the lock file.
- Q: How do you manage secrets?
  A: Environment variables. Locally from `.env` (git-ignored); in the cloud from the platform's
  secret settings. Code never contains keys.
- Q: Why Python 3.11, not the newest?
  A: Stable and supported by every library we use; newest versions sometimes lack wheels.

### Note: LF vs CRLF warning
Windows ends lines with CRLF, Linux with LF. Our app runs on Linux (Docker, Render, GitHub
Actions). `.gitattributes` makes git store every text file with LF, so a script edited on
Windows never breaks on Linux with errors like `/bin/sh^M: bad interpreter`.

## Step 2: Configuration (`app/config.py`)

**What we did**
- One `Settings` class lists every setting the app uses: 3 secrets, model names, business
  rules (auto-approve limit), retrieval sizes.
- `pydantic-settings` fills it from environment variables, or from `.env` when running locally.
- Secrets use `SecretStr`, so printing or logging settings shows `**********`, not the key.
- `get_settings()` builds it once and caches it (`lru_cache`).
- 4 tests prove: values load, secrets stay hidden, a missing secret fails immediately,
  and an invalid number (negative limit) is rejected.

**Why**
- Fail fast: if `GROQ_API_KEY` is missing, the app crashes at startup with a clear message,
  not 10 minutes later in the middle of a customer's request.
- One source of truth: every module asks `get_settings()`; nobody reads `os.environ` directly.
- 12-factor rule "config in the environment": the same Docker image runs on laptop, Render
  or AWS; only environment variables change. This is what makes a future AWS move easy.
- Business rules (like the $10 auto-approve limit) are config, not hard-coded, so a manager's
  change does not need a code change.

**Why not the alternatives**
- `os.getenv("GROQ_API_KEY")` everywhere: no validation, returns `None` silently, typos in names
  are not caught, and the same string is repeated in many files.
- A `config.yaml` file with keys inside: secrets end up committed.
- Plain `str` for secrets: one `print(settings)` in a log leaks the key.

**Mentor questions**
- Q: What happens if a secret is missing in production?
  A: Settings validation fails at startup, the container exits, and the deploy is marked failed.
  Nothing half-works.
- Q: How do you stop keys appearing in logs?
  A: `SecretStr` masks them; the real value is only read with `.get_secret_value()` at the
  moment of the API call.
- Q: How would this work on AWS?
  A: The same variables come from ECS task definitions or Secrets Manager. No code change.
