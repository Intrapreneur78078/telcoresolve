"""Live check of the Groq key and strict structured output. Run: uv run python scripts/check_groq.py"""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.llm.groq import GroqClient
from app.privacy import mask


class Check(BaseModel):
    model_config = ConfigDict(extra="forbid")
    topic: Literal["billing", "network", "other"]
    amount_mentioned: float | None


raw = "Call me at 555-123-4567: why am I charged $12 for Total Tech Expert? I never asked for it!"
text, counts = mask(raw)
print(f"Masked before sending: {text}  {counts}")
client = GroqClient()
out = client.structured("Classify the customer message.", text, Check, step="check")
print(f"Reply (validated): {out}")
print(f"Calls: {client.calls}")
