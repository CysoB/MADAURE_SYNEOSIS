"""Deduplication and origin clustering.

1. Exact: same canonical URL or same content hash.
2. Near-duplicate: MinHash/LSH on word shingles (character shingles for CJK).
3. Origin: two documents share an `origin_cluster_id` when they are near-duplicates, or when
   both carry the same wire-agency attribution (AFP/Reuters/AP) with moderate similarity.
Corroboration counts origins, never articles.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass

import numpy as np
from datasketch import MinHash, MinHashLSH

NUM_PERM = 128
# datasketch >= 2.0 needs the scheme to rebuild a MinHash from stored values.
SCHEME = "affine32"
_WIRE = {
    "AFP": re.compile(r"\bAFP\b|Agence France[- ]Presse", re.I),
    "Reuters": re.compile(r"\bReuters\b"),
    "AP": re.compile(r"\(AP\)|\bAssociated Press\b|\bAP\s*[-—–]\s"),
    "APS": re.compile(r"\bAPS\b|Algérie Presse Service"),
    "Kyodo": re.compile(r"\bKyodo\b|共同通信"),
}
_WORD = re.compile(r"\w+", re.U)


def content_hash(title: str, text: str) -> str:
    normalized = " ".join(_WORD.findall(f"{title}\n{text}".lower()))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def detect_wire_agency(text: str) -> str | None:
    for agency, pattern in _WIRE.items():
        if pattern.search(text):
            return agency
    return None


def _shingles(text: str, k: int = 3) -> set[str]:
    lowered = text.lower()
    if re.search(r"[぀-鿿]", lowered):  # CJK: character 4-grams
        chars = re.sub(r"\s+", "", lowered)
        return {chars[i : i + 4] for i in range(max(len(chars) - 3, 0))}
    words = _WORD.findall(lowered)
    return {" ".join(words[i : i + k]) for i in range(max(len(words) - k + 1, 0))}


def make_minhash(text: str) -> MinHash | None:
    """None when the text is too short to compare meaningfully."""
    shingles = _shingles(text)
    if len(shingles) < 8:
        return None
    mh = MinHash(num_perm=NUM_PERM, scheme=SCHEME)
    mh.update_batch([s.encode("utf-8") for s in shingles])
    return mh


def minhash_to_bytes(mh: MinHash) -> bytes:
    return np.asarray(mh.hashvalues, dtype=np.uint32).tobytes()


def minhash_from_bytes(data: bytes) -> MinHash:
    return MinHash(
        num_perm=NUM_PERM, hashvalues=np.frombuffer(data, dtype=np.uint32), scheme=SCHEME
    )


@dataclass(frozen=True)
class OriginMatch:
    document_id: uuid.UUID
    origin_cluster_id: uuid.UUID
    similarity: float
    reason: str  # "near_duplicate" | "wire"


class DedupIndex:
    """In-memory LSH index, rebuilt from PostgreSQL (recent documents) at worker start."""

    def __init__(self, near_dup_threshold: float = 0.5, wire_threshold: float = 0.25) -> None:
        self.near_dup_threshold = near_dup_threshold
        self.wire_threshold = wire_threshold
        # LSH recall is tuned on the lowest threshold; exact Jaccard estimates decide.
        self._lsh = MinHashLSH(threshold=wire_threshold, num_perm=NUM_PERM)
        self._entries: dict[str, tuple[MinHash, uuid.UUID, str | None]] = {}
        self.added: list[str] = []  # in order: a transaction that fails takes its own back

    def __len__(self) -> int:
        return len(self._entries)

    def add(
        self, document_id: uuid.UUID, cluster_id: uuid.UUID, mh: MinHash, agency: str | None
    ) -> None:
        key = str(document_id)
        if key in self._entries:
            return
        self._lsh.insert(key, mh)
        self._entries[key] = (mh, cluster_id, agency)
        self.added.append(key)

    def forget_since(self, count: int) -> None:
        for key in self.added[count:]:
            self._lsh.remove(key)
            self._entries.pop(key, None)
        del self.added[count:]

    def match(self, mh: MinHash, agency: str | None) -> OriginMatch | None:
        best: OriginMatch | None = None
        for key in self._lsh.query(mh):
            other, cluster_id, other_agency = self._entries[key]
            similarity = mh.jaccard(other)
            if similarity >= self.near_dup_threshold:
                reason = "near_duplicate"
            elif agency and agency == other_agency and similarity >= self.wire_threshold:
                reason = "wire"
            else:
                continue
            if best is None or similarity > best.similarity:
                best = OriginMatch(uuid.UUID(key), cluster_id, similarity, reason)
        return best
