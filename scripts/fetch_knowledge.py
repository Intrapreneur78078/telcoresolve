"""Download the real public documents the agent will search, and save them as plain text.

Sources (US government works, public domain):
  - eCFR (official Code of Federal Regulations) via its free API
  - FCC consumer guides from fcc.gov (web pages and PDFs)

Run:    uv run python scripts/fetch_knowledge.py
Output: knowledge/sources/<id>.txt   (one file per document, committed to git)
        knowledge/sources/index.json (title, url, type, fetch date for each document)
"""

import io
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

import httpx
from bs4 import BeautifulSoup
from pypdf import PdfReader

OUT_DIR = Path("knowledge/sources")
# fcc.gov blocks scripts (HTTP 403). Fallback: save the file from a normal browser into this
# folder as <id>.pdf (web pages: Ctrl+P -> "Save as PDF"). The script then reads it from here.
MANUAL_DIR = Path("knowledge/manual")
ECFR = "https://www.ecfr.gov/api/versioner/v1"
HEADERS = {"User-Agent": "Mozilla/5.0 (TelcoResolve student project; contact via GitHub)"}

# (id, title, kind, location)
#   kind "ecfr": location = (title_number, section)
#   kind "html"/"pdf": location = URL
SOURCES = [
    ("cfr-47-64-2401", "47 CFR 64.2401 - Truth-in-billing requirements",
     "ecfr", ("47", "64.2401")),
    ("cfr-47-76-309", "47 CFR 76.309 - Cable customer service obligations (billing, refunds, credits)",
     "ecfr", ("47", "76.309")),
    ("cfr-47-76-1619", "47 CFR 76.1619 - Information on cable subscriber bills",
     "ecfr", ("47", "76.1619")),
    ("fcc-understanding-your-bill", "FCC Guide - Understanding Your Telephone Bill",
     "pdf", "https://www.fcc.gov/sites/default/files/understanding_your_telephone_bill.pdf"),
    # Note: the FCC's separate "Cramming" guide now redirects to the guide above, which
    # contains the cramming FAQs, so it is not listed separately (it would be a duplicate).
    ("fcc-cable-bill-protections", "FCC Guide - Consumer Protections for Cable Bills",
     "pdf", "https://www.fcc.gov/sites/default/files/consumer_protections_for_cable_bills.pdf"),
    # "Phone Bill Facts" was dropped: it is a designed flyer with ~500 characters of text,
    # all of it covered by the "Understanding Your Telephone Bill" guide.
]


def get(client: httpx.Client, url: str, **params) -> httpx.Response:
    """GET with retries for temporary errors (rate limits, server hiccups)."""
    for attempt in range(4):
        r = client.get(url, params=params or None)
        if r.status_code == 200:
            return r
        if r.status_code in (429, 500, 502, 503, 504):
            wait = 2 ** attempt * 2
            print(f"  HTTP {r.status_code}, retrying in {wait}s")
            time.sleep(wait)
            continue
        r.raise_for_status()
    r.raise_for_status()
    return r


def latest_ecfr_date(client: httpx.Client, title: str) -> str:
    titles = get(client, f"{ECFR}/titles.json").json()["titles"]
    t = next(t for t in titles if str(t["number"]) == title)
    return t.get("up_to_date_as_of") or t["latest_issue_date"]


def fetch_ecfr(client: httpx.Client, title: str, section: str) -> str:
    on = latest_ecfr_date(client, title)
    xml = get(client, f"{ECFR}/full/{on}/title-{title}.xml", section=section).text
    root = ET.fromstring(xml)
    lines = []
    for el in root.iter():
        if el.tag in ("HEAD", "P", "FP"):  # headings and paragraphs
            text = " ".join("".join(el.itertext()).split())
            if text:
                lines.append(text)
    return "\n\n".join(lines)


def fetch_html(client: httpx.Client, url: str) -> str:
    soup = BeautifulSoup(get(client, url).text, "html.parser")
    main = soup.find("main") or soup.body
    for tag in main.find_all(["script", "style", "nav", "footer", "aside", "form"]):
        tag.decompose()
    lines = []
    for el in main.find_all(["h1", "h2", "h3", "h4", "p", "li"]):
        text = " ".join(el.get_text(" ").split())
        if text and text not in lines[-3:]:  # skip immediate repeats
            lines.append(("## " + text) if el.name in ("h1", "h2", "h3", "h4") else text)
    return "\n\n".join(lines)


def fetch_pdf(client: httpx.Client, url: str) -> str:
    reader = PdfReader(io.BytesIO(get(client, url).content))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def read_manual_pdf(doc_id: str) -> str | None:
    path = MANUAL_DIR / f"{doc_id}.pdf"
    if not path.exists():
        return None
    reader = PdfReader(path)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    index, failed = [], []
    with httpx.Client(headers=HEADERS, timeout=60, follow_redirects=True) as client:
        for doc_id, title, kind, loc in SOURCES:
            print(f"Fetching {doc_id} ...")
            try:
                if kind == "ecfr":
                    text = fetch_ecfr(client, *loc)
                    url = f"https://www.ecfr.gov/current/title-{loc[0]}/section-{loc[1]}"
                elif kind == "html":
                    text, url = fetch_html(client, loc), loc
                else:
                    text, url = fetch_pdf(client, loc), loc
            except Exception as exc:  # one bad source must not stop the others
                manual = read_manual_pdf(doc_id) if kind != "ecfr" else None
                if manual is None:
                    print(f"  FAILED: {str(exc).splitlines()[0]}")
                    print(f"  -> save it from your browser as {MANUAL_DIR / (doc_id + '.pdf')}")
                    failed.append(doc_id)
                    continue
                print("  download blocked, using manually saved copy")
                text, url, kind = manual, loc, "pdf (manual browser download)"
            if len(text) < 500:
                print(f"  FAILED: only {len(text)} characters extracted")
                failed.append(doc_id)
                continue
            (OUT_DIR / f"{doc_id}.txt").write_text(f"# {title}\n\n{text}\n", encoding="utf-8",
                                                   newline="\n")
            index.append({"id": doc_id, "title": title, "type": kind, "url": url,
                          "fetched": date.today().isoformat(), "chars": len(text)})
            print(f"  ok: {len(text):,} characters")

    (OUT_DIR / "index.json").write_text(json.dumps(index, indent=2) + "\n", encoding="utf-8",
                                        newline="\n")
    print(f"\nSaved {len(index)} documents to {OUT_DIR}")
    if failed:
        print(f"Failed: {failed}  (re-run later, or tell Claude)")


if __name__ == "__main__":
    main()
