"""CHIEF 5.0 Phase 14 — Multi-Source Research Agent with Citation Validation & Contradiction Detection."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..storage import redact_secrets
from .documents import document_to_presentation, write_docx

_HIGH_TRUST_DOMAINS = (".gov", ".edu", "openai.com", "microsoft.com", "python.org", "github.com", "arxiv.org", "w3.org", "ietf.org")
_NUM_UNIT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(%|(?:ms|s|gb|mb|dollars|usd)\b)", re.IGNORECASE)


@dataclass(frozen=True)
class ResearchSource:
    url: str
    title: str
    excerpt: str
    retrieved_at: str = field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    quality_score: float = 0.0


@dataclass(frozen=True)
class ResearchClaim:
    claim: str
    source_urls: tuple[str, ...]
    confidence: str  # "high" | "medium" | "low" | "conflicting"
    quote: str = ""


def score_source_quality(url: str) -> float:
    """Rank source authority deterministically (HTTPS + domain trust)."""
    p = urlparse(str(url or ""))
    if p.scheme not in ("http", "https") or not p.hostname:
        return 0.0
    score = 0.45 if p.scheme == "https" else 0.20
    host = p.hostname.lower()
    if any(host.endswith(d) or host == d.lstrip(".") for d in _HIGH_TRUST_DOMAINS):
        score += 0.45
    elif host.endswith(".org"):
        score += 0.25
    else:
        score += 0.15
    return round(min(1.0, score), 2)


def detect_contradictions(sources: list[ResearchSource]) -> list[dict[str, Any]]:
    """Flag numeric unit disagreements across sources (e.g. `12%` vs `45%`)."""
    by_unit: dict[str, list[tuple[float, str]]] = {}
    for src in sources:
        for val_s, unit in _NUM_UNIT_RE.findall(src.excerpt):
            try:
                by_unit.setdefault(unit.lower(), []).append((float(val_s), src.url))
            except ValueError:
                continue
    conflicts: list[dict[str, Any]] = []
    for unit, vals in by_unit.items():
        nums = sorted({v for v, _u in vals})
        if len(nums) >= 2 and (nums[-1] - nums[0]) / max(1.0, abs(nums[0])) >= 0.25:
            conflicts.append({"unit": unit, "values": nums, "sources": sorted({u for _v, u in vals})})
    return conflicts


def build_research_brief(topic: str, raw_sources: list[ResearchSource], *, max_quote_chars: int = 240) -> dict[str, Any]:
    """Deduplicate, rank sources, cap quotes, detect contradictions, and produce claim-to-source Markdown."""
    seen_urls: set[str] = set()
    ranked: list[ResearchSource] = []
    for s in raw_sources:
        u = s.url.strip()
        if not u or u in seen_urls:
            continue
        seen_urls.add(u)
        clean_ex = redact_secrets(" ".join(s.excerpt.split()))[:max_quote_chars]
        ranked.append(ResearchSource(url=u, title=redact_secrets(s.title), excerpt=clean_ex, retrieved_at=s.retrieved_at, quality_score=score_source_quality(u)))
    ranked.sort(key=lambda x: x.quality_score, reverse=True)

    conflicts = detect_contradictions(ranked)
    claims = [
        ResearchClaim(
            claim=s.excerpt,
            source_urls=(s.url,),
            confidence=("conflicting" if conflicts else ("high" if s.quality_score >= 0.8 else "medium")),
            quote=s.excerpt[:max_quote_chars],
        )
        for s in ranked
        if s.excerpt
    ]
    md_lines = [f"# Research Brief: {topic}", ""]
    if conflicts:
        md_lines.append("## Contradictions Detected")
        for c in conflicts:
            md_lines.append(f"- Conflicting `{c['unit']}` figures: {c['values']} across {', '.join(c['sources'])}")
        md_lines.append("")
    md_lines.append("## Findings & Citations")
    for cl in claims:
        md_lines.append(f"- [{cl.confidence}] {cl.claim} ([source]({cl.source_urls[0]}))")
    md_lines.extend(["", "## Bibliography"])
    for idx, s in enumerate(ranked, start=1):
        md_lines.append(f"{idx}. [{s.title}]({s.url}) — quality `{s.quality_score}`, retrieved `{s.retrieved_at}`")
    return {
        "topic": topic,
        "sources": ranked,
        "claims": claims,
        "contradictions": conflicts,
        "markdown": "\n".join(md_lines) + "\n",
    }


def export_research_bundle(topic: str, raw_sources: list[ResearchSource], out_dir: str | Path) -> dict[str, Any]:
    """Export a cited research brief as Markdown, `.docx` Word report, and `.pptx` summary deck."""
    dest = Path(out_dir).resolve(strict=False)
    dest.mkdir(parents=True, exist_ok=True)
    brief = build_research_brief(topic, raw_sources)
    md_path = dest / "research_brief.md"
    md_path.write_text(brief["markdown"], encoding="utf-8")
    docx_path = write_docx(dest / "research_brief.docx", f"Research Brief: {topic}", [c.claim for c in brief["claims"]])
    pptx_info = document_to_presentation(brief["markdown"], dest / "research_summary.pptx", title=topic)
    return {
        "ok": True,
        "markdown_path": str(md_path),
        "docx_path": str(docx_path),
        "pptx_path": pptx_info["path"],
        "slide_count": pptx_info["slide_count"],
        "contradictions": brief["contradictions"],
    }
