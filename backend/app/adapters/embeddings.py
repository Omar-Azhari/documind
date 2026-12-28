"""Embedding adapters.

`hashing` (default) is a deterministic embedding computed in-process: word unigrams and character trigrams are
hashed into a fixed-size signed vector (the "hashing trick"), TF-weighted and L2-normalised. It captures surface
similarity (shared terms, partial identifiers such as SKU fragments, morphological variants) - not meaning.
It is labelled as such in the UI. `none` turns vector search off and leaves full-text search on its own.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from functools import lru_cache
from typing import Protocol

from app.core.config import get_settings

_TOKEN = re.compile(r"[a-z0-9]+(?:[-./][a-z0-9]+)*")


class Embedder(Protocol):
    name: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _features(text: str) -> Counter[str]:
    feats: Counter[str] = Counter()
    for tok in _TOKEN.findall(text.lower()):
        feats["w:" + tok] += 2
        for part in re.split(r"[-./]", tok):
            if part and part != tok:
                feats["w:" + part] += 1
        padded = f"^{tok}$"
        for i in range(len(padded) - 2):
            feats["c:" + padded[i : i + 3]] += 1
    return feats


class HashingEmbedder:
    def __init__(self, dim: int) -> None:
        self.dim = dim
        self.name = f"hashed-ngrams-v1-{dim}"

    def _vec(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for feat, tf in _features(text).items():
            h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "big")
            idx = h % self.dim
            sign = 1.0 if (h >> 63) & 1 else -1.0
            vec[idx] += sign * (1.0 + math.log(tf))
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._vec(t) for t in texts]


@lru_cache
def get_embedder() -> Embedder | None:
    s = get_settings()
    if s.embeddings_provider == "none":
        return None
    return HashingEmbedder(s.embeddings_dim)
