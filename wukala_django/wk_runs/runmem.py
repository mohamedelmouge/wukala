"""Cross-run agency memory: retrieval over past runs' artifacts.

Grounded in retrieval-augmented generation (Lewis et al., 2020,
arXiv:2005.11401): a model does better when its prompt carries passages
retrieved from an external store. For wukala the store is the agency's own
history - the artifacts of previous runs in runs_root - so the researcher,
product owner, scrum master and architect start each run remembering what
the agency already decided and built for similar ideas.

Everything is local and stdlib-only: documents are chunked into passages,
scored with tf-idf cosine over a shared vocabulary (Arabic and Latin
tokens alike), and the top passages are formatted into a bounded prompt
block. No embeddings, no network, no new dependencies.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# artifacts worth remembering, in priority order
MEMORY_ARTIFACTS = (
    "01-research.md",
    "01a-business-canvas.md",
    "02-product.md",
    "03-sprint-backlog.md",
    "04-design.md",
    "05b-code-map.md",
    "05p-product-fit.md",
    "06-review.md",
    "07b-static-gate.md",
)

MAX_RUNS_SCANNED = 20       # most recent runs only
MAX_CHUNKS_PER_DOC = 4      # a single run cannot flood the block
CHUNK_SIZE = 1100           # chars, paragraph-aligned
CHUNK_OVERLAP = 120
DEFAULT_MAX_CHUNKS = 3      # retrieved passages in the prompt
MAX_BLOCK_CHARS = 3600      # hard cap for small local models

# GraphRAG-style distilled memory (M58, Edge et al., arXiv:2404.16130): each completed run is summarized once into a structured memory card; retrieval prefers these dense global summaries over raw log fragments, exactly GraphRAG's claim that global answers need summarization, not chunk retrieval.
MEMORY_CARD = "09-memory-card.md"
MAX_CARDS = 2  # distilled summaries per prompt block

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)


def _tokens(text: str) -> List[str]:
    return [t for t in _TOKEN_RE.findall(text.lower()) if len(t) > 1]


def _chunk(text: str) -> List[str]:
    """Split into paragraph-aligned passages of about CHUNK_SIZE chars."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: List[str] = []
    current = ""
    for para in paragraphs:
        if len(para) > CHUNK_SIZE:
            # long paragraph: hard-wrap it with a small overlap
            start = 0
            while start < len(para):
                piece = para[start : start + CHUNK_SIZE]
                candidate = (current + "\n\n" + piece).strip() if current else piece
                chunks.append(candidate)
                current = ""
                start += CHUNK_SIZE - CHUNK_OVERLAP
            continue
        candidate = (current + "\n\n" + para).strip() if current else para
        if len(candidate) > CHUNK_SIZE and current:
            chunks.append(current)
            current = para
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def _collect_documents(
    runs_root: Path, exclude_run_id: Optional[str]
) -> List[Tuple[str, str, str]]:
    """(run_id, artifact name, text) for recent runs, newest first."""
    docs: List[Tuple[str, str, str]] = []
    if not runs_root.is_dir():
        return docs
    run_dirs = sorted(
        (d for d in runs_root.iterdir() if d.is_dir()),
        key=lambda d: d.stat().st_mtime,
        reverse=True,
    )
    for run_dir in run_dirs[:MAX_RUNS_SCANNED]:
        if exclude_run_id and run_dir.name == exclude_run_id:
            continue
        for artifact in MEMORY_ARTIFACTS:
            path = run_dir / artifact
            if not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if text.strip():
                docs.append((run_dir.name, artifact, text))
    return docs


def _tfidf_vectors(
    chunks: List[str], query: str
) -> Tuple[List[Dict[str, float]], Dict[str, float]]:
    """Cosine-ready tf-idf vectors for chunks and the query."""
    docs_tokens = [_tokens(c) for c in chunks]
    df: Counter = Counter()
    for tokens in docs_tokens:
        for tok in set(tokens):
            df[tok] += 1
    n_docs = max(1, len(chunks))

    def vector(tokens: List[str]) -> Dict[str, float]:
        tf = Counter(tokens)
        vec: Dict[str, float] = {}
        for tok, count in tf.items():
            idf = math.log((n_docs + 1) / (df.get(tok, 0) + 1)) + 1.0
            vec[tok] = (count / max(1, len(tokens))) * idf
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        return {tok: v / norm for tok, v in vec.items()}

    return [vector(t) for t in docs_tokens], vector(_tokens(query))


def _cosine(a: Dict[str, float], b: Dict[str, float]) -> float:
    small, big = (a, b) if len(a) <= len(b) else (b, a)
    return sum(v * big.get(tok, 0.0) for tok, v in small.items())


def retrieve(
    runs_root: Path,
    query: str,
    exclude_run_id: Optional[str] = None,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
) -> List[Tuple[str, str, str]]:
    """Top passages as (run_id, artifact, passage), best first."""
    docs = _collect_documents(Path(runs_root), exclude_run_id)
    if not docs or not query.strip():
        return []
    flat: List[Tuple[str, str, str]] = []  # run, artifact, chunk
    for run_id, artifact, text in docs:
        for chunk in _chunk(text)[:MAX_CHUNKS_PER_DOC]:
            flat.append((run_id, artifact, chunk))
    if not flat:
        return []
    vectors, qvec = _tfidf_vectors([c for _, _, c in flat], query)
    scored = [(_cosine(vec, qvec), item) for vec, item in zip(vectors, flat)]
    scored = [s for s in scored if s[0] > 0.0]
    scored.sort(key=lambda s: s[0], reverse=True)

    picked: List[Tuple[str, str, str]] = []
    per_doc: Counter = Counter()
    for score, (run_id, artifact, chunk) in scored:
        if len(picked) >= max_chunks:
            break
        if per_doc[(run_id, artifact)] >= 2:
            continue  # diversity: at most 2 passages per artifact
        per_doc[(run_id, artifact)] += 1
        picked.append((run_id, artifact, chunk))
    return picked


def _collect_cards(
    runs_root: Path, exclude_run_id: Optional[str]
) -> List[Tuple[str, str]]:
    """(run_id, card text) for recent runs that have a memory card."""
    cards: List[Tuple[str, str]] = []
    if not runs_root.is_dir():
        return cards
    run_dirs = sorted(
        (d for d in runs_root.iterdir() if d.is_dir()),
        key=lambda d: d.stat().st_mtime,
        reverse=True,
    )
    for run_dir in run_dirs[:MAX_RUNS_SCANNED]:
        if exclude_run_id and run_dir.name == exclude_run_id:
            continue
        path = run_dir / MEMORY_CARD
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if text:
            cards.append((run_dir.name, text))
    return cards


def retrieve_cards(
    runs_root: Path,
    query: str,
    exclude_run_id: Optional[str] = None,
    max_cards: int = MAX_CARDS,
) -> List[Tuple[str, str]]:
    """Top memory cards as (run_id, card text), best first (M58)."""
    cards = _collect_cards(Path(runs_root), exclude_run_id)
    if not cards or not query.strip():
        return []
    vectors, qvec = _tfidf_vectors([text for _, text in cards], query)
    scored = [
        (_cosine(vec, qvec), item) for vec, item in zip(vectors, cards)
    ]
    scored = [s for s in scored if s[0] > 0.0]
    scored.sort(key=lambda s: s[0], reverse=True)
    return [item for _, item in scored[:max_cards]]


def build_memory_context(
    runs_root: Path,
    query: str,
    exclude_run_id: Optional[str] = None,
    max_chunks: int = DEFAULT_MAX_CHUNKS,
) -> str:
    """Bounded prompt block, or "" when nothing relevant exists."""
    cards = retrieve_cards(runs_root, query, exclude_run_id)
    picked = retrieve(runs_root, query, exclude_run_id, max_chunks)
    if not cards and not picked:
        return ""
    lines = [
        "RELEVANT MEMORY FROM PAST RUNS (the agency's own history - reuse "
        "what fits, do not copy blindly):",
        "",
    ]
    total = 0
    # distilled run summaries first (M58): denser and more reliable than
    # raw fragments, then raw passages fill the remaining budget
    for run_id, card in cards:
        header = f"--- distilled summary of run {run_id} (memory card) ---"
        body = card
        room = MAX_BLOCK_CHARS - total - len(header) - 2
        if room <= 200:
            break
        if len(body) > room:
            body = body[:room].rstrip() + " ..."
        lines.append(header)
        lines.append(body)
        lines.append("")
        total += len(header) + len(body) + 2
    for run_id, artifact, chunk in picked:
        header = f"--- from run {run_id} ({artifact}) ---"
        body = chunk
        room = MAX_BLOCK_CHARS - total - len(header) - 2
        if room <= 200:
            break
        if len(body) > room:
            body = body[:room].rstrip() + " ..."
        lines.append(header)
        lines.append(body)
        lines.append("")
        total += len(header) + len(body) + 2
    return "\n".join(lines).strip() + "\n"
