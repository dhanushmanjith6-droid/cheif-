"""CHIEF 5.0 Extension #12 — Node-Based Visual Workflow Builder (Save, Validate, Version & Compile)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SUPPORTED_NODE_TYPES: frozenset[str] = frozenset(
    {
        "trigger",
        "ai_reasoning",
        "browser",
        "files",
        "office",
        "wait",
        "condition",
        "approval",
        "notification",
        "output",
        "verification",
    }
)


@dataclass
class WorkflowNode:
    node_id: str
    node_type: str
    label: str
    config: dict[str, Any] = field(default_factory=dict)
    x: int = 0
    y: int = 0


@dataclass
class WorkflowEdge:
    src: str
    dst: str
    condition: str = ""


@dataclass
class VisualWorkflow:
    workflow_id: str
    name: str
    version: int = 1
    nodes: list[WorkflowNode] = field(default_factory=list)
    edges: list[WorkflowEdge] = field(default_factory=list)

    def validate(self) -> tuple[bool, list[str]]:
        errors: list[str] = []
        ids = {n.node_id for n in self.nodes}
        for n in self.nodes:
            if n.node_type not in SUPPORTED_NODE_TYPES:
                errors.append(f"Unsupported node_type '{n.node_type}' on '{n.node_id}'.")
        for e in self.edges:
            if e.src not in ids or e.dst not in ids:
                errors.append(f"Edge {e.src}->{e.dst} references missing node.")
        # Cycle check via DFS
        adj: dict[str, list[str]] = {nid: [] for nid in ids}
        for e in self.edges:
            if e.src in adj and e.dst in ids:
                adj[e.src].append(e.dst)
        visiting: set[str] = set()
        visited: set[str] = set()

        def _dfs(u: str) -> bool:
            if u in visiting:
                return True
            if u in visited:
                return False
            visiting.add(u)
            for v in adj.get(u, []):
                if _dfs(v):
                    return True
            visiting.remove(u)
            visited.add(u)
            return False

        if any(_dfs(nid) for nid in ids):
            errors.append("Workflow contains a cycle.")
        return (not errors), errors

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    @classmethod
    def from_json(cls, raw: str) -> VisualWorkflow:
        d = json.loads(raw)
        return cls(
            workflow_id=str(d["workflow_id"]),
            name=str(d["name"]),
            version=int(d.get("version", 1)),
            nodes=[WorkflowNode(**n) for n in d.get("nodes") or []],
            edges=[WorkflowEdge(**e) for e in d.get("edges") or []],
        )

    def save(self, path: str | Path) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(self.to_json(), encoding="utf-8")
        return p

    def dry_run_trace(self) -> dict[str, Any]:
        ok, errs = self.validate()
        if not ok:
            return {"ok": False, "errors": errs, "steps": []}
        return {
            "ok": True,
            "workflow_id": self.workflow_id,
            "version": self.version,
            "steps": [{"node_id": n.node_id, "type": n.node_type, "label": n.label, "status": "dry_run_ok"} for n in self.nodes],
        }
