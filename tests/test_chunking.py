from app.rag.chunking import MAX_CHARS, build_chunks, cfr_blocks, policy_blocks

CHUNKS = build_chunks()


def test_every_document_is_chunked():
    docs = {c.doc_id for c in CHUNKS}
    assert {"internal-policy", "cfr-47-64-2401", "cfr-47-76-309", "cfr-47-76-1619",
            "fcc-understanding-your-bill", "fcc-cable-bill-protections"} <= docs


def test_chunks_are_size_limited_and_ids_unique():
    assert all(len(c.text) <= MAX_CHARS + 200 for c in CHUNKS)  # +200 for the title/label header
    assert len({c.chunk_id for c in CHUNKS}) == len(CHUNKS)


def test_every_policy_section_is_findable_by_label():
    labels = {c.label for c in CHUNKS if c.doc_id == "internal-policy"}
    assert {f"POL-{i}" for i in range(1, 14)} == labels


def test_cfr_labels_follow_paragraph_markers():
    text = "(a) First rule.\n\n(b) Second rule:\n\n(1) Detail one.\n\n(2) Detail two."
    labels = [label for label, _ in cfr_blocks(text, "76.309")]
    assert labels == ["47 CFR 76.309(a)", "47 CFR 76.309(b)", "47 CFR 76.309(b)(1)",
                      "47 CFR 76.309(b)(2)"]


def test_credit_timing_rule_lands_in_a_labelled_chunk():
    hit = [c for c in CHUNKS if "next billing cycle" in c.text and c.doc_id == "cfr-47-76-309"]
    assert hit and hit[0].label.startswith("47 CFR 76.309(c)")


def test_page_boilerplate_removed():
    # The page header/footer lines must be gone. (The phone number itself may still appear
    # legitimately in "File a complaint ... By phone: 1-888-CALL-FCC" - that is real content.)
    header = "Federal Communications Commission · Consumer and Governmental Affairs Bureau"
    footer = "TTY: 1-888-TELL-FCC (1-888-835-5322) · www.fcc.gov"
    guide_text = [c.text for c in CHUNKS if c.doc_id.startswith("fcc-")]
    assert not any(header in t or footer in t for t in guide_text)


def test_policy_blocks_ignore_preamble():
    assert policy_blocks("# Title\n> note\n## POL-1 Scope\nText.")[0] == ("POL-1", "POL-1 Scope")


def test_roman_numerals_are_not_mistaken_for_letters():
    text = "(a) A.\n\n(b) B.\n\n(c) C.\n\n(3) Three.\n\n(i) Roman one.\n\n(v) Roman five."
    labels = [label for label, _ in cfr_blocks(text, "76.309")]
    assert labels[-2:] == ["47 CFR 76.309(c)(3)", "47 CFR 76.309(c)(3)"]
