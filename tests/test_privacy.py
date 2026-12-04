import pytest

from app.privacy import mask


@pytest.mark.parametrize("raw,expected", [
    ("mail me at john.doe@gmail.com", "mail me at [EMAIL]"),
    ("call 555-123-4567 now", "call [PHONE] now"),
    ("my number is (555) 123 4567", "my number is [PHONE]"),
    ("acct 123456789012 is wrong", "acct [ACCOUNT_NO] is wrong"),
    ("card 4111 1111 1111 1111 charged", "card [CARD] charged"),
    ("see https://t.co/abc123", "see [URL]"),
    ("hey @JohnSmith99 look", "hey [HANDLE] look"),
    ("my zip code 00693", "my [ZIP]"),
])
def test_personal_data_is_masked(raw, expected):
    assert mask(raw)[0] == expected


@pytest.mark.parametrize("text", [
    "charged $12 for total tech expert",
    "my bill went up $40",
    "paid $355.74 last month",
    "out for 28 hours",
    "@user said they would credit it",      # already anonymised: keep
    "Note 8 down payment",
    "fix this @comcastcares",                # company support account: not personal data
])
def test_useful_details_are_kept(text):
    assert mask(text)[0] == text


def test_counts_are_reported():
    _, counts = mask("a@b.com and c@d.org, call 555-123-4567")
    assert counts == {"[EMAIL]": 2, "[PHONE]": 1}
