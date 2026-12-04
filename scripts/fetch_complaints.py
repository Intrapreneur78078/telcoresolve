"""Download real customer-support conversations and keep only US telecom billing complaints.

Source: "Customer Support on Twitter" conversations (Hugging Face mirror,
TNE-AI/customer-support-on-twitter-conversation). Real customers, real brands.
Licence of the original Kaggle dataset: CC BY-NC-SA 4.0 (non-commercial, fine for this demo).

Run:  uv run python scripts/fetch_complaints.py
Output: data/processed/telecom_billing_complaints.jsonl
"""

import json
import re
import urllib.request
from pathlib import Path

import pandas as pd

SOURCE_URL = (
    "https://huggingface.co/api/datasets/TNE-AI/customer-support-on-twitter-conversation"
    "/parquet/default/train/0.parquet"
)
RAW_FILE = Path("data/raw/twitter_support.parquet")
OUT_FILE = Path("data/processed/telecom_billing_complaints.jsonl")

# US telecom / cable support accounts we care about.
TELECOM_ACCOUNTS = {
    "sprintcare", "TMobileHelp", "VerizonSupport", "Ask_Spectrum", "comcastcares",
    "ATTCares", "AskFrontier", "CoxHelp", "XfinitySupport", "GoDaddyHelp_x",
}

# Words that signal a billing problem (case-insensitive).
BILLING_WORDS = re.compile(
    r"\b(bill|billed|billing|charge[sd]?|overcharg\w*|refund\w*|fee|fees|credit|"
    r"payment|paid|autopay|price|pricing|invoice)\b|\$\s?\d",
    re.IGNORECASE,
)


def download(url: str, dest: Path) -> None:
    """Download once; skip if the file is already there (re-running is cheap)."""
    if dest.exists():
        print(f"Already downloaded: {dest} ({dest.stat().st_size / 1e6:.0f} MB)")
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".part")
    print(f"Downloading {url} ...")
    urllib.request.urlretrieve(url, tmp)
    tmp.rename(dest)  # rename only after a complete download, so no half files
    print(f"Saved {dest} ({dest.stat().st_size / 1e6:.0f} MB)")


def split_turns(conversation: str) -> tuple[str, str]:
    """Return (customer opening message, first support reply) from a conversation."""
    customer, support = [], ""
    for line in conversation.splitlines():
        line = line.strip()
        if line.startswith("Customer:"):
            if support:          # customer spoke again after support -> stop
                break
            customer.append(line.removeprefix("Customer:").strip())
        elif line.startswith("Support:"):
            if not customer:     # conversation started by support -> skip
                return "", ""
            support = line.removeprefix("Support:").strip()
            break
    return " ".join(customer), support


def main() -> None:
    download(SOURCE_URL, RAW_FILE)
    df = pd.read_parquet(RAW_FILE, columns=["conversation_id", "company", "conversation"])
    print(f"Total conversations: {len(df):,}")

    present = sorted(set(df["company"].dropna()) & TELECOM_ACCOUNTS)
    print(f"Telecom accounts found in data: {present}")
    df = df[df["company"].isin(TELECOM_ACCOUNTS)]
    print(f"Telecom conversations: {len(df):,}")

    rows = []
    for r in df.itertuples(index=False):
        complaint, reply = split_turns(r.conversation)
        if len(complaint) < 30 or not BILLING_WORDS.search(complaint):
            continue
        rows.append({
            "id": r.conversation_id,
            "company": r.company,
            "complaint": complaint,
            "support_reply": reply,
        })

    OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    with OUT_FILE.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"Billing complaints kept: {len(rows):,} -> {OUT_FILE}")
    print(pd.Series([r["company"] for r in rows]).value_counts().to_string())
    print("\nThree examples:")
    for row in rows[:3]:
        print(f"- [{row['company']}] {row['complaint'][:160]}")


if __name__ == "__main__":
    main()
