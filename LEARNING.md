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

## Step 3: Real complaint data (`scripts/fetch_complaints.py`)

**What we did**
- Download ~800K real customer-support Twitter conversations (one 217 MB Parquet file).
- Keep only US telecom support accounts (sprintcare, TMobileHelp, VerizonSupport, ...).
- Keep only the customer's opening message, and only if it is about billing
  (words like bill, charge, refund, fee, or a dollar amount).
- Save the result as JSON Lines (one complaint per line) in `data/processed/`.
- We also keep the company's real first reply. Later it helps us judge our agent's answers.

**Why**
- Mentors want real data: these are real customers writing the way real customers write
  (typos, slang, emojis, anger). Synthetic text is too clean and hides real problems.
- Filtering early: the agent only handles billing; feeding it every topic would waste tokens
  and make evaluation unclear.
- The download is skipped if the file exists, and saved via a temporary `.part` file, so a
  network failure never leaves a broken half-file that looks complete.

**Why not the alternatives**
- Loading the whole dataset into the app at runtime: slow start, 217 MB of RAM on a 512 MB
  server. We prepare data once, offline, and ship only the small result.
- Committing the 217 MB raw file to git: GitHub rejects files over 100 MB and it bloats the
  repo forever. `data/raw/` is in `.gitignore`; anyone can re-download with the script.
- Keyword filter vs. an LLM classifier for filtering: keywords are free, instant and
  predictable for a first cut. The LLM classifies the issue type later, inside the agent.
- Parquet vs CSV: Parquet is compressed and lets us read only the 3 columns we need.

**Known limitation (say it before the mentor does)**
- Keyword filtering is not perfect: some kept messages mention "credit" or "$" but are not
  billing complaints. The agent's first step classifies and can mark them "not billing".
- Data is from ~2017 (Twitter era). The wording of complaints has not changed much; we use
  current FCC rules for the answers.

**Mentor questions**
- Q: Is this data real? A: Yes, public tweets to official support accounts; user handles were
  already anonymised in the dataset, and we mask any remaining personal info before the LLM.
- Q: How do you reproduce the dataset? A: One script; same input file gives the same output.

### Step 3b: Cleaning (`scripts/clean_complaints.py`)

**What we saw in the real data (10,889 rows)**
- 1,675 messages contain links, 4,469 contain anonymised handles like `@115714`.
- HTML codes like `&amp;` instead of `&`.
- Exact duplicates (same text posted twice).
- Messages that are not complaints at all: news links, competitor ads, jokes.

**What we did**
- Unescape HTML, remove links, replace `@115714` with `@user`, squash spaces.
- Drop rows shorter than 30 characters after cleaning, and drop duplicates.
- Pick a fixed random sample of 500 (seed 42) and commit only that file.

**Why**
- Cleaner input = fewer tokens (cheaper, faster) and less confusion for the LLM.
- Fixed seed: you, your teammate and CI all work on the identical 500 rows.
- We do NOT remove non-complaints here. Real traffic contains them too, so the agent must
  learn to say "not a billing complaint" and stop. That is a real production behaviour.

**Why not the alternatives**
- Cleaning inside the fetch script: separate steps can be re-run independently (no
  re-download to change a cleaning rule).
- Committing all 10K rows: not needed for the app; 500 is enough for development and evals,
  and the full set can be rebuilt with two commands.

## Step 4: Real knowledge base (`scripts/fetch_knowledge.py`)

**What we did**
- Download 7 real public documents and save each as plain text in `knowledge/sources/`:
  - 3 federal regulations from eCFR (official API): truth-in-billing (47 CFR 64.2401),
    cable customer service incl. refunds/credits (76.309), cable bill contents (76.1619).
  - 4 FCC consumer guides (web pages and PDFs) on bills, cramming, cable bills.
- `index.json` records each document's title, URL and fetch date (provenance).

**Why**
- Real regulations = the agent's answers can cite the actual law a telecom company follows.
- Saved once, committed to git: the app never browses the web at runtime. If fcc.gov is down
  or changes its page layout, our agent still works.
- US government documents are public domain, so committing them is allowed.
- Provenance (URL + date) answers "where did this answer come from, and how fresh is it?"
- Retries with growing waits (2s, 4s, 8s...) on rate limits/server errors; one failed source
  does not stop the others; a document with almost no text is treated as a failure
  (catches "we downloaded an error page" problems).

**Why not the alternatives**
- Scraping at runtime: slow, fragile, and the site can block or change at any time.
- Copying text by hand: not reproducible, and you cannot prove where it came from.
- Saving raw HTML: full of menus and footers; plain text is smaller and cleaner to search.
- eCFR API instead of scraping ecfr.gov pages: an official API is stable and allowed.

**Mentor questions**
- Q: What if a regulation changes? A: Re-run the script; `index.json` shows the fetch date,
  and git shows exactly what changed in the text.
- Q: Is any of this knowledge invented? A: No. The only document we write ourselves is the
  internal resolution policy (next step), and it is labelled as such.

### Step 4b: fcc.gov blocked our script (HTTP 403)
- eCFR (an official API) worked; fcc.gov pages returned 403 Forbidden. Big sites use bot
  protection that blocks scripts even for public documents.
- Our design already handled it well: the 3 good documents were saved, the 4 failures were
  listed, nothing crashed.
- Fix: a documented fallback. A human saves the 4 files once from a normal browser into
  `knowledge/manual/`; the script reads them from there and records
  "manual browser download" in `index.json`, so provenance stays honest.
- Why not fake a browser or use a mirror site to get around the block: the site owner chose
  to block scripts; respecting that is the professional choice, and mirrors may be outdated.
- The FCC "Cramming" guide URL now redirects to "Understanding Your Telephone Bill", which
  already contains the cramming FAQs. We removed it from the list: indexing the same text
  twice would make search return duplicates. (Real-world lesson: sources move and merge;
  check what a URL actually serves.)
- "Microsoft Print to PDF" saves pages as pictures (no text layer), so 0 characters were
  extracted. The size check caught it instead of silently indexing empty documents.
  Fix: use the browser's own "Save as PDF", or download the original PDF.
- Dropped "Phone Bill Facts": an infographic with ~500 characters, already covered by the
  bill guide. Fewer, richer documents beat many thin ones for search quality.
- The bill guide web page saved as a PDF still gave almost no text (the page renders its
  content in a way the print-out does not keep). The FCC publishes the same guide as an
  official PDF, so we switched the source to that PDF. Lesson: prefer the publisher's own
  document file over a print-out of a web page.

## Step 5: Internal resolution policy (`knowledge/internal/resolution_policy.md`)

**What we did**
- Wrote the company's billing resolution rules as 13 numbered sections (POL-1 ... POL-13):
  issue types, money formulas, approval limits, escalation triggers, privacy, timing, tone.
- Clearly labelled as an illustrative internal policy, and linked to the real regulations.

**Why**
- Enterprise knowledge = public law + private company rules. No company publishes its refund
  rules, so we wrote a realistic one based on the real FCC rules.
- Numbered sections (POL-4) make citations exact: the agent can say "credit per POL-4" and code
  can check that POL-4 really exists.
- Money rules are simple formulas, so Python can recompute every credit the LLM proposes.
  This is our main hallucination check for amounts.
- Approval limits and escalation triggers are explicit, so the human-in-the-loop decision is a
  rule, not the LLM's mood.

**Why not the alternatives**
- Letting the LLM decide credits "reasonably": inconsistent between runs, impossible to audit.
- Hiding the rules only in code: business people cannot read code; the policy document is what
  a manager approves, and the code implements it. (The $10 limit lives in both: settings and
  POL-9. The tests will check they agree.)

**Mentor questions**
- Q: Is this policy real? A: It is illustrative, written by us, and labelled so. Its timing
  rules come from real regulations (47 CFR 76.309, 76.1619).
- Q: What if the policy changes? A: Edit the document, re-index, and the version line shows
  which policy a decision used.
