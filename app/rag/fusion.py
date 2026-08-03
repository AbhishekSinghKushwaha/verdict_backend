from app.core.constants import FUSION_TOP_N, RRF_K


def rrf_fuse(
    ranked_lists: list[list[dict]], k: int = RRF_K, top_n: int = FUSION_TOP_N
) -> list[dict]:
    """RRF: score(d) = sum over lists of 1 / (k + rank_in_list).

    Why RRF over score averaging: cosine similarity (0-1) and ts_rank
    (unbounded) are on incompatible scales. Ranks are always comparable.
    k=60 is the value from the original Cormack et al. paper.
    """
    scores: dict[str, float] = {}
    docs: dict[str, dict] = {}
    for lst in ranked_lists:
        for rank, doc in enumerate(lst or []):
            doc_id = doc.get("id")
            if doc_id is None:
                continue    # nothing to fuse on; an RPC returned an odd shape
            scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (k + rank + 1)
            docs[doc_id] = doc
    fused = sorted(scores, key=scores.get, reverse=True)[:top_n]
    return [{**docs[d], "rrf_score": scores[d]} for d in fused]