"""Split the knowledge documents into small, labelled chunks for search.

Each chunk carries a citation label, so the agent can cite exactly where a fact came from:
  - internal policy   -> "POL-4"
  - regulations       -> "47 CFR 76.309(c)(3)"
  - FCC guides        -> the nearest heading, e.g. "How can I protect myself against cramming?"
The label and document title are also written at the top of each chunk's text
("contextual chunking"), so a chunk still makes sense when read alone.
"""

import json
import re
from dataclasses import dataclass
from pathlib import Path

SOURCES_DIR = Path("knowledge/sources")
POLICY_FILE = Path("knowledge/internal/resolution_policy.md")
MAX_CHARS = 1000  # ~250 tokens: small enough to be precise, big enough to keep a rule whole

# Lines repeated on every PDF page: they add no meaning and make all chunks look alike.
BOILERPLATE = [
    re.compile(r"^Federal Communications Commission ·"),
    re.compile(r"^1-888-CALL-FCC"),
    re.compile(r"^Consumer Guide\s*$"),
    re.compile(r"^\d{1,2}\s*$"),  # page numbers
]


@dataclass
class Chunk:
    chunk_id: str       # "cfr-47-76-309#3"
    doc_id: str
    doc_title: str
    url: str
    label: str          # citation label
    text: str           # what gets embedded and shown to the LLM

    def to_dict(self) -> dict:
        return self.__dict__.copy()


def _is_boilerplate(line: str) -> bool:
    return any(p.search(line.strip()) for p in BOILERPLATE)


def _split_long(text: str, limit: int = MAX_CHARS) -> list[str]:
    """Split text longer than `limit` at sentence ends."""
    if len(text) <= limit:
        return [text]
    sentences = re.split(r"(?<=[.;:?!])\s+", text)
    parts, current = [], ""
    for s in sentences:
        if current and len(current) + len(s) + 1 > limit:
            parts.append(current)
            current = s
        else:
            current = f"{current} {s}".strip()
    if current:
        parts.append(current)
    return parts


def _pack(blocks: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Join consecutive blocks with the same label until MAX_CHARS; split oversize ones."""
    packed: list[tuple[str, str]] = []
    for label, text in blocks:
        if packed and packed[-1][0] == label and len(packed[-1][1]) + len(text) + 1 <= MAX_CHARS:
            packed[-1] = (label, packed[-1][1] + "\n" + text)
        else:
            packed.extend((label, part) for part in _split_long(text))
    return packed


# ---------- one block-splitter per document type ----------

def policy_blocks(text: str) -> list[tuple[str, str]]:
    blocks, label = [], None
    for line in text.splitlines():
        m = re.match(r"^## (POL-\d+)\s+(.*)", line)
        if m:
            label = m.group(1)
            blocks.append((label, f"{m.group(1)} {m.group(2)}"))
        elif label and line.strip():
            blocks.append((label, line.strip()))
    return blocks


def _is_next_letter(marker: str, current: str) -> bool:
    """(i), (v), (x) can be a letter OR a roman numeral. Treat a marker as the next top-level
    letter only if it follows the current one: after (h) comes letter (i); after (c)(1) an (i)
    is the roman numeral one."""
    if len(marker) != 1:
        return False                      # (ii), (iv)... are always roman numerals
    expected = "a" if not current else chr(ord(current) + 1)
    return marker == expected


def cfr_blocks(text: str, section: str) -> list[tuple[str, str]]:
    """Track paragraph markers (a), (1) so each block knows e.g. '47 CFR 76.309(c)(3)'."""
    blocks, lvl1, lvl2 = [], "", ""
    for para in (p.strip() for p in text.split("\n\n")):
        if not para or para.startswith("#") or para.startswith("§"):
            continue
        m = re.match(r"^\(([a-z]+)\)", para)
        if m and _is_next_letter(m.group(1), lvl1):
            lvl1, lvl2 = m.group(1), ""
        elif m := re.match(r"^\((\d+)\)", para):
            lvl2 = m.group(1)
        label = f"47 CFR {section}" + (f"({lvl1})" if lvl1 else "") + (f"({lvl2})" if lvl2 else "")
        blocks.append((label, para))
    return blocks


def guide_blocks(text: str, title: str) -> list[tuple[str, str]]:
    """PDF text: drop page boilerplate, rejoin wrapped lines, label by nearest heading."""
    lines = [ln.rstrip() for ln in text.splitlines()[1:] if ln.strip() and not _is_boilerplate(ln)]
    blocks, heading, para = [], title, ""

    def flush():
        nonlocal para
        if para:
            blocks.append((heading, para.strip()))
        para = ""

    for ln in lines:
        s = ln.strip()
        is_bullet = s.startswith(("•", "o ", "- "))
        is_heading = (len(s) < 90 and not is_bullet and not s.endswith((".", ",", ";"))
                      and s[:1].isupper() and (s.endswith("?") or len(s.split()) <= 8))
        if is_heading:
            flush()
            heading = s
        elif is_bullet:
            flush()
            para = s
        else:
            para = f"{para} {s}".strip()
    flush()
    return blocks


# ---------- build all chunks ----------

def build_chunks() -> list[Chunk]:
    index = json.loads((SOURCES_DIR / "index.json").read_text(encoding="utf-8"))
    docs = [(d["id"], d["title"], d["url"], (SOURCES_DIR / f"{d['id']}.txt").read_text(
        encoding="utf-8")) for d in index]
    docs.append(("internal-policy", "TelcoResolve Billing Resolution Policy (internal)",
                 str(POLICY_FILE), POLICY_FILE.read_text(encoding="utf-8")))

    chunks: list[Chunk] = []
    for doc_id, title, url, text in docs:
        if doc_id == "internal-policy":
            blocks = policy_blocks(text)
        elif doc_id.startswith("cfr-"):
            section = re.search(r"\d+\.\d+$", doc_id.replace("cfr-47-", "").replace("-", ".")).group()
            blocks = cfr_blocks(text, section)
        else:
            blocks = guide_blocks(text, title)
        for n, (label, body) in enumerate(_pack(blocks)):
            chunks.append(Chunk(chunk_id=f"{doc_id}#{n}", doc_id=doc_id, doc_title=title, url=url,
                                label=label, text=f"{title} | {label}\n{body}"))
    return chunks
