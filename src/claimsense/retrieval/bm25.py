"""Lexical BM25 retrieval over the policy clause corpus (ADR-013).

Deterministic, dependency-free and fast for a corpus of tens of clauses. Clause IDs
(e.g. "END-PD") are indexed as tokens, so a query that names a clause finds it.
Every search is recorded in a RetrievalLog; the citation verifier only accepts
clause IDs that appear there.
"""

from __future__ import annotations

import math
import re
import threading
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from claimsense.contracts.pas import Clause, WordingExport

_TOKEN = re.compile(r"[a-z0-9]+(?:[.-][a-z0-9]+)*")
_STOPWORDS = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "to",
        "was",
        "were",
        "will",
        "with",
        "we",
        "you",
        "your",
        "any",
        "all",
        "this",
        "these",
        "those",
        "not",
    ]
)


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOPWORDS]


@dataclass(frozen=True)
class ClauseHit:
    clause_id: str
    title: str
    text: str
    score: float


@dataclass
class RetrievalLog:
    """Clause IDs returned to the model during one decision run."""

    queries: list[str] = field(default_factory=list)
    returned_ids: set[str] = field(default_factory=set)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, query: str, hits: list[ClauseHit]) -> None:
        with self._lock:
            self.queries.append(query)
            self.returned_ids.update(h.clause_id for h in hits)


class ClauseRetriever:
    """Okapi BM25 over clause id + title + text, scoped to one wording version."""

    def __init__(self, clauses: list[Clause], k1: float = 1.5, b: float = 0.75) -> None:
        if not clauses:
            raise ValueError("clause corpus is empty")
        self.wording_version = clauses[0].wording_version
        self._clauses = clauses
        self._docs = [tokenize(f"{c.clause_id} {c.title} {c.text}") for c in clauses]
        self._tf = [Counter(d) for d in self._docs]
        self._avg_len = sum(len(d) for d in self._docs) / len(self._docs)
        df = Counter(term for doc in self._docs for term in set(doc))
        n = len(self._docs)
        self._idf = {term: math.log(1 + (n - f + 0.5) / (f + 0.5)) for term, f in df.items()}
        self._k1, self._b = k1, b

    @property
    def clause_ids(self) -> set[str]:
        return {c.clause_id for c in self._clauses}

    def search(self, query: str, top_k: int = 8) -> list[ClauseHit]:
        terms = tokenize(query)
        scored: list[ClauseHit] = []
        for clause, doc, tf in zip(self._clauses, self._docs, self._tf, strict=True):
            score = 0.0
            for term in terms:
                if term not in tf:
                    continue
                freq = tf[term]
                norm = freq + self._k1 * (1 - self._b + self._b * len(doc) / self._avg_len)
                score += self._idf[term] * freq * (self._k1 + 1) / norm
            if score > 0:
                scored.append(ClauseHit(clause.clause_id, clause.title, clause.text, round(score, 4)))
        scored.sort(key=lambda h: (-h.score, h.clause_id))
        return scored[:top_k]


def load_clause_corpus(path: Path) -> ClauseRetriever:
    return ClauseRetriever(WordingExport.model_validate_json(path.read_text()).clauses)
