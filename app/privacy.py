"""Mask personal data before any text leaves our system (e.g. to Groq).

The mentor's rule: only masked data goes to the external LLM. Money amounts are kept,
because the agent needs them ("$12 charge"), and they do not identify a person.
"""

import re

# Order matters: emails before handles, cards before long numbers.
PATTERNS: list[tuple[str, re.Pattern]] = [
    ("[EMAIL]", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("[URL]", re.compile(r"https?://\S+|www\.\S+")),
    ("[CARD]", re.compile(r"\b\d(?:[ -]?\d){12,15}\b")),
    ("[PHONE]", re.compile(r"(?<!\$)(?:\+?1[ .-]?)?\(?\b\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}\b")),
    ("[ACCOUNT_NO]", re.compile(r"(?<![\$\d.])\b\d{8,}\b")),
    ("[ZIP]", re.compile(r"\b(?:zip(?: code)?|postal code)[:\s]*\d{5}\b", re.IGNORECASE)),
]


# Company support accounts are not personal data: keep them (they tell the agent who is meant).
COMPANY_HANDLES = {"sprintcare", "tmobilehelp", "verizonsupport", "ask_spectrum", "comcastcares",
                   "coxhelp", "attcares", "xfinitysupport", "user"}  # @user = already anonymised
HANDLE = re.compile(r"(?<![\w.])@(\w{2,})")


def mask(text: str) -> tuple[str, dict[str, int]]:
    """Return (masked text, how many of each kind were masked)."""
    counts: dict[str, int] = {}
    for token, pattern in PATTERNS:
        text, n = pattern.subn(token, text)
        if n:
            counts[token] = counts.get(token, 0) + n

    def handle(m: re.Match) -> str:
        if m.group(1).lower() in COMPANY_HANDLES:
            return m.group(0)
        counts["[HANDLE]"] = counts.get("[HANDLE]", 0) + 1
        return "[HANDLE]"

    return HANDLE.sub(handle, text), counts
