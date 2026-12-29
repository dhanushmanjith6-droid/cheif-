"""CHIEF 5.0 Phase 4 — Consent-Gated Meeting Intelligence Service."""

from __future__ import annotations

import re
from typing import Any

from .storage import redact_secrets

_ACTION_RE = re.compile(r"\b(?:action\s*item|todo|will\s+\w+|need(?:s)?\s+to|follow\s*up(?:\s+with)?|deadline)\b[:\-]?\s*(.+)", re.I)
_DECISION_RE = re.compile(r"\b(?:decided|agreed|approved|confirmed|we\s+will\s+use|conclusion)\b[:\-]?\s*(.+)", re.I)


class MeetingIntelligenceService:
    """Processes meeting transcripts ONLY when explicit recording/transcription consent is granted."""

    def analyze_transcript(
        self,
        title: str,
        transcript: str,
        *,
        attendees: list[str] | None = None,
        consent_granted: bool = False,
    ) -> dict[str, Any]:
        if not consent_granted:
            return {
                "ok": False,
                "error": "Explicit recording/transcription consent is required before analyzing meeting audio or text.",
            }
        clean = redact_secrets(str(transcript or "").strip())
        if not clean:
            return {"ok": False, "error": "Empty transcript."}

        lines = [ln.strip() for ln in re.split(r"[\r\n]+|(?<=[.!?])\s+", clean) if ln.strip()]
        decisions: list[str] = []
        action_items: list[str] = []
        for ln in lines:
            if _DECISION_RE.search(ln):
                decisions.append(ln[:240])
            if _ACTION_RE.search(ln):
                action_items.append(ln[:240])

        summary_lines = lines[:3]
        recipients = list(attendees or [])
        follow_up_draft = {
            "to": recipients,
            "subject": f"Meeting Summary & Next Steps: {title}",
            "body": (
                f"Hi team,\n\nSummary for {title}:\n"
                + "\n".join(f"- {s}" for s in summary_lines)
                + ("\n\nDecisions:\n" + "\n".join(f"- {d}" for d in decisions) if decisions else "")
                + ("\n\nAction Items:\n" + "\n".join(f"- {a}" for a in action_items) if action_items else "")
                + "\n"
            ),
            "requires_approval_to_send": True,
        }
        reminders = [{"title": a[:80], "requires_approval": True} for a in action_items[:5]]
        return {
            "ok": True,
            "title": str(title),
            "summary": " ".join(summary_lines)[:500],
            "decisions": decisions,
            "action_items": action_items,
            "notes_markdown": f"# {title}\n\n## Summary\n" + "\n".join(f"- {s}" for s in summary_lines)
            + "\n\n## Decisions\n" + ("\n".join(f"- {d}" for d in decisions) or "- None recorded")
            + "\n\n## Action Items\n" + ("\n".join(f"- [ ] {a}" for a in action_items) or "- None recorded") + "\n",
            "follow_up_email_draft": follow_up_draft,
            "proposed_reminders": reminders,
        }
