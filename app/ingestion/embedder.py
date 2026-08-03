from sentence_transformers import SentenceTransformer

from app.core.constants import (
    BGE_DOC_PREFIX,
    BGE_QUERY_PREFIX,
    EMBEDDING_BATCH_SIZE,
    EMBEDDING_MODEL,
)

# Module-level load: happens once per worker process, ~90MB model.
_model = SentenceTransformer(EMBEDDING_MODEL)

# Kept as a module-level alias because `app.rag.hyde` imports it by name.
BGE_PREFIX = BGE_DOC_PREFIX


def embed_chunks(chunks: list[dict]) -> list[dict]:
    texts = [BGE_DOC_PREFIX + c["text"] for c in chunks]
    # One batched call. normalize=True so cosine similarity
    # reduces to a dot product (faster in pgvector).
    vectors = _model.encode(
        texts,
        normalize_embeddings=True,
        batch_size=EMBEDDING_BATCH_SIZE,
        show_progress_bar=False,
    )
    for chunk, vec in zip(chunks, vectors):
        chunk["embedding"] = vec.tolist()
    return chunks


def embed_query(query: str) -> list[float]:
    # Query prefix, not the document prefix — BGE is trained asymmetrically.
    return _model.encode(
        BGE_QUERY_PREFIX + query, normalize_embeddings=True
    ).tolist()
