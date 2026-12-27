"""Privacy-local Knowledge Card matcher built purely from indexed schema.org/JSON-LD/OG entities."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from app.database.models import Document
from app.retrieval.keyword_retriever import RetrievedCandidate

_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)


@dataclass(frozen=True, slots=True)
class MatchedKnowledgeCard:
    """Single local structured entity card matched for the active search query."""

    entity_type: str
    name: str
    description: str
    source_url: str
    source_domain: str
    source_format: str
    facts: tuple[tuple[str, str], ...]
    same_as: tuple[str, ...]
    image_url: str | None
    document_id: int


def _tokens(text: str) -> set[str]:
    return {t.lower() for t in _WORD_RE.findall(text) if len(t) >= 2}


def select_knowledge_card(
    query: str,
    candidates: list[RetrievedCandidate],
    *,
    max_scan: int = 12,
) -> MatchedKnowledgeCard | None:
    """Select the highest-matching structured entity from top ranked documents."""
    q_norm = " ".join(query.strip().lower().split())
    if not q_norm or len(q_norm) < 2:
        return None
    q_tokens = _tokens(q_norm)
    if not q_tokens:
        return None

    best_score = 0.0
    best_card: MatchedKnowledgeCard | None = None

    for cand in candidates[:max_scan]:
        doc: Document = cand.document
        raw_entities = getattr(doc, "entities_json", "[]") or "[]"
        try:
            entities = json.loads(raw_entities)
        except (TypeError, json.JSONDecodeError):
            continue
        if not isinstance(entities, list):
            continue
        for entry in entities:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            if not name:
                continue
            n_norm = " ".join(name.lower().split())
            n_tokens = _tokens(n_norm)
            if not n_tokens:
                continue

            overlap = len(q_tokens & n_tokens)
            if overlap == 0:
                continue

            score = overlap / max(1, len(q_tokens))
            if q_norm == n_norm:
                score += 2.0
            elif q_norm in n_norm or n_norm in q_norm:
                score += 0.8
            fmt = str(entry.get("source_format") or "local")
            if fmt == "json-ld":
                score += 0.35
            elif fmt == "schema.org":
                score += 0.20

            # Require strong match so unrelated pages never produce misleading cards
            if score < 0.95:
                continue
            if score > best_score:
                best_score = score
                raw_facts = entry.get("facts") or []
                facts: list[tuple[str, str]] = []
                if isinstance(raw_facts, list):
                    for item in raw_facts[:10]:
                        if isinstance(item, dict):
                            lbl = str(item.get("label") or "").strip()
                            val = str(item.get("value") or "").strip()
                            if lbl and val:
                                facts.append((lbl, val))
                raw_same = entry.get("same_as") or []
                same_as = (
                    tuple(str(u) for u in raw_same[:6] if isinstance(u, str))
                    if isinstance(raw_same, list)
                    else ()
                )
                img_raw = entry.get("image_url")
                best_card = MatchedKnowledgeCard(
                    entity_type=str(entry.get("entity_type") or "Thing")[:64],
                    name=name[:256],
                    description=str(entry.get("description") or "")[:512],
                    source_url=str(entry.get("source_url") or doc.url),
                    source_domain=str(entry.get("source_domain") or cand.domain_host),
                    source_format=fmt,
                    facts=tuple(facts),
                    same_as=same_as,
                    image_url=str(img_raw) if isinstance(img_raw, str) and img_raw else None,
                    document_id=doc.id,
                )
    return best_card
