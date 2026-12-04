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
