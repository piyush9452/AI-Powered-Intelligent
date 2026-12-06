"""
Layer 4 — semantic similarity.

Backends
--------
* ``sentence-transformers`` (``all-MiniLM-L6-v2`` by default): dense embeddings that
  capture meaning ("raw banana" ~ "raw banana for curry").
* ``tfidf``: a dependency-free character n-gram TF-IDF model. Robust to spelling
  variants and always available, so the app degrades gracefully when PyTorch /
  the model download is unavailable.

The semantic score is *supporting evidence only*: the matching engine never lets
a purely semantic similarity produce an automatic update.
"""
from __future__ import annotations

import logging
import math
from collections import Counter
from functools import lru_cache

import numpy as np

logger = logging.getLogger(__name__)


@lru_cache(maxsize=2)
def _load_sentence_model(model_name: str):
    from sentence_transformers import SentenceTransformer  # heavy import, done lazily

    return SentenceTransformer(model_name)


class _TfidfCharEncoder:
    """Character n-gram TF-IDF vectors with L2 normalisation (pure numpy)."""

    def __init__(self, ngram_range: tuple[int, int] = (2, 4)):
        self.ngram_range = ngram_range
        self.vocab: dict[str, int] = {}
        self.idf: np.ndarray | None = None

    def _grams(self, text: str) -> Counter:
        grams: Counter = Counter()
        for word in text.split():
            w = f" {word} "
            for n in range(self.ngram_range[0], self.ngram_range[1] + 1):
                grams.update(w[i:i + n] for i in range(max(len(w) - n + 1, 0)))
        return grams

    def fit(self, corpus: list[str]) -> "_TfidfCharEncoder":
        df: Counter = Counter()
        for doc in corpus:
            df.update(set(self._grams(doc)))
        self.vocab = {g: i for i, g in enumerate(sorted(df))}
        n = max(len(corpus), 1)
        self.idf = np.array([math.log((1 + n) / (1 + df[g])) + 1 for g in sorted(df)])
        return self

    def encode(self, texts: list[str]) -> np.ndarray:
        assert self.idf is not None, "fit() must be called first"
        mat = np.zeros((len(texts), len(self.vocab)), dtype=np.float32)
        for r, text in enumerate(texts):
            for g, c in self._grams(text).items():
                j = self.vocab.get(g)
                if j is not None:
                    mat[r, j] = (1 + math.log(c)) * self.idf[j]
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        return mat / norms


class SemanticMatcher:
    """Computes a [0, 1] similarity matrix between query names and catalogue names."""

    def __init__(self, backend: str = "auto", model_name: str = "all-MiniLM-L6-v2"):
        self.requested_backend = backend
        self.model_name = model_name
        self.backend = "tfidf"
        self.status_message = ""
        self._model = None
        if backend in ("auto", "sentence-transformers"):
            try:
                self._model = _load_sentence_model(model_name)
                self.backend = "sentence-transformers"
                self.status_message = f"Sentence-Transformers ({model_name})"
            except Exception as exc:  # ImportError, offline, etc.
                self.status_message = f"TF-IDF char n-grams (sentence-transformers unavailable: {type(exc).__name__})"
                logger.warning("Semantic backend fallback to TF-IDF: %s", exc)
        if self.backend == "tfidf" and not self.status_message:
            self.status_message = "TF-IDF char n-grams"

    def similarity(self, queries: list[str], candidates: list[str]) -> np.ndarray:
        if not queries or not candidates:
            return np.zeros((len(queries), len(candidates)), dtype=np.float32)
        if self._model is not None:
            q = self._model.encode(queries, normalize_embeddings=True, show_progress_bar=False)
            c = self._model.encode(candidates, normalize_embeddings=True, show_progress_bar=False)
        else:
            enc = _TfidfCharEncoder().fit(candidates + queries)
            q, c = enc.encode(queries), enc.encode(candidates)
        sim = np.asarray(q) @ np.asarray(c).T
        return np.clip(sim, 0.0, 1.0)
