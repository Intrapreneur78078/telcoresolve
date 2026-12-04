"""Agent step 1: turn a raw, messy complaint into structured data (with the LLM)."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.llm.groq import GroqClient
from app.policy import ISSUE_TYPES
from app.privacy import mask

PROMPT_FILE = Path("prompts/understand.md")
IssueType = Literal[ISSUE_TYPES]  # same list as the policy engine: one source of truth


class Understanding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issue_type: IssueType
    summary: str
    search_query: str
    disputed_amount: float | None
    mentions_legal_action: bool
    sentiment: Literal["calm", "frustrated", "angry"]


@lru_cache
def load_prompt(path: Path = PROMPT_FILE) -> tuple[str, str]:
    """Return (prompt text, version). The version is stored with every decision."""
    text = path.read_text(encoding="utf-8")
    version = re.search(r"version:\s*(\d+)", text).group(1)
    return text, f"understand-v{version}"


def understand(llm: GroqClient, complaint: str) -> tuple[Understanding, str, dict]:
    """Mask the complaint, ask the LLM, return (understanding, prompt version, masking counts)."""
    masked, counts = mask(complaint)
    system, version = load_prompt()
    result = llm.structured(system, f"<complaint>\n{masked}\n</complaint>", Understanding,
                            step="understand", max_tokens=1200)
    return result, version, counts
