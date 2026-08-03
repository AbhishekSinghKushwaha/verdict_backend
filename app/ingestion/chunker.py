from app.core.constants import (
    CHARS_PER_PAGE,
    MAX_CHUNK_TOKENS,
    MIN_GENERAL_PARAGRAPH_CHARS,
    TOKEN_ESTIMATE_RATIO,
    ClauseType,
)

CLAUSE_KEYWORDS: dict[str, list[str]] = {
    "payment": ["payment", "fee", "invoice", "price", "compensation", "payable"],
    "renewal": ["renew", "auto-renew", "renewal", "evergreen", "extension"],
    "termination": ["terminat", "cancel", "expire", "end of term", "wind down"],
    "indemnification": ["indemnif", "liability", "damages", "hold harmless"],
    "confidentiality": ["confidential", "non-disclosure", "proprietary", "nda"],
    "governing_law": ["governed by", "jurisdiction", "venue", "governing law"],
}


def detect_clause_type(paragraph: str) -> str:
    lowered = paragraph.lower()
    scores = {
        ctype: sum(1 for kw in kws if kw in lowered)
        for ctype, kws in CLAUSE_KEYWORDS.items()
    }
    best = max(scores, key=scores.get)
    return best if scores[best] > 0 else ClauseType.GENERAL.value


def chunk_document(text: str, max_tokens: int = MAX_CHUNK_TOKENS) -> list[dict]:
    """Group consecutive same-type paragraphs into chunks under max_tokens.

    Why not fixed-size chunks: a payment clause split mid-sentence
    embeds poorly and retrieves worse. Semantic boundaries beat
    arbitrary ones for legal text.
    """
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    max_chars = max_tokens * TOKEN_ESTIMATE_RATIO

    chunks: list[dict] = []
    current: dict | None = None
    cursor = 0

    for para in paragraphs:
        ctype = detect_clause_type(para)
        if ctype == ClauseType.GENERAL.value and len(para) < MIN_GENERAL_PARAGRAPH_CHARS:
            cursor += len(para) + 2
            continue

        same_type = current and current["clause_type"] == ctype
        fits = current and len(current["text"]) + len(para) < max_chars

        if same_type and fits:
            current["text"] += "\n\n" + para
            current["end_char"] = cursor + len(para)
        else:
            if current:
                chunks.append(current)
            current = {
                "text": para,
                "clause_type": ctype,
                "start_char": cursor,
                "end_char": cursor + len(para),
            }
        cursor += len(para) + 2

    if current:
        chunks.append(current)

    # Rough page estimate, for citation anchors in the UI.
    for c in chunks:
        c["page_estimate"] = c["start_char"] // CHARS_PER_PAGE + 1
    return chunks