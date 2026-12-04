"""Clean the raw telecom billing complaints and pick a fixed working sample.

Input : data/processed/telecom_billing_complaints.jsonl   (from fetch_complaints.py)
Output: data/processed/complaints_clean.jsonl             (all cleaned rows, git-ignored)
        data/complaints_sample.jsonl                      (500 rows, committed to git)

Run:  uv run python scripts/clean_complaints.py
"""

import html
import json
import random
import re
from pathlib import Path

IN_FILE = Path("data/processed/telecom_billing_complaints.jsonl")
CLEAN_FILE = Path("data/processed/complaints_clean.jsonl")
SAMPLE_FILE = Path("data/complaints_sample.jsonl")
SAMPLE_SIZE = 500
SEED = 42  # fixed seed -> everyone gets the same 500 rows

URL = re.compile(r"https?://\S+")
ANON_HANDLE = re.compile(r"@\d+")          # dataset already replaced user handles with numbers
SPACES = re.compile(r"\s+")


def clean(text: str) -> str:
    text = html.unescape(text)             # "&amp;" -> "&"
    text = URL.sub("", text)               # links add nothing the agent can read
    text = ANON_HANDLE.sub("@user", text)  # same meaning, less noise
    return SPACES.sub(" ", text).strip()


def main() -> None:
    rows = [json.loads(line) for line in IN_FILE.open(encoding="utf-8")]
    print(f"Input rows: {len(rows):,}")

    seen, cleaned = set(), []
    dropped_short = dropped_dupe = 0
    for row in rows:
        text = clean(row["complaint"])
        if len(text) < 30:
            dropped_short += 1
            continue
        key = text.lower()
        if key in seen:
            dropped_dupe += 1
            continue
        seen.add(key)
        cleaned.append({**row, "complaint": text, "support_reply": clean(row["support_reply"])})

    print(f"Dropped (too short after cleaning): {dropped_short}")
    print(f"Dropped (duplicates): {dropped_dupe}")
    print(f"Clean rows: {len(cleaned):,}")

    with CLEAN_FILE.open("w", encoding="utf-8") as f:
        for row in cleaned:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    sample = random.Random(SEED).sample(cleaned, SAMPLE_SIZE)
    with SAMPLE_FILE.open("w", encoding="utf-8") as f:
        for row in sample:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"Sample of {SAMPLE_SIZE} -> {SAMPLE_FILE}")

    print("\nFive cleaned examples:")
    for row in sample[:5]:
        print(f"- [{row['company']}] {row['complaint'][:180]}")


if __name__ == "__main__":
    main()
