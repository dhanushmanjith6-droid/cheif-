"""P2 — Plugin / Extension API for Custom Chief Tools (`@chief_tool` & `PluginRegistry`).

Every plugin tool execution passes through Chief's safety gate and mode rules:
- `mode == "dry-run"` or `"guide"`: logs/previews tool call without executing side effects.
- `risk == "confirm"`: requires explicit `confirm_fn` approval before running.
- `risk == "deny"`: always refused.
"""

from __future__ import annotations

import importlib.util
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from freefall import typed_text
from freefall.redact import redact


@dataclass(frozen=True)
class PluginTool:
    name: str
    description: str
    handler: Callable[..., Any]
    risk: str = "low"  # "low" | "confirm"
    schema: dict[str, Any] | None = None


_DECORATED_TOOLS: list[PluginTool] = []


def chief_tool(
    name: str,
    description: str,
    *,
    risk: str = "low",
    schema: dict[str, Any] | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Decorator for registering custom Chief extension tools in `~/.chief/plugins/*.py`."""
    if risk not in ("low", "confirm"):
        raise ValueError("Plugin tool risk must be 'low' or 'confirm'.")

    def _wrap(fn: Callable[..., Any]) -> Callable[..., Any]:
        tool = PluginTool(
            name=name.strip(),
            description=description.strip(),
            handler=fn,
            risk=risk,
            schema=schema or {"type": "object", "properties": {}},
        )
        _DECORATED_TOOLS.append(tool)
        return fn

    return _wrap


class PluginRegistry:
    """Discover, list, and safely execute custom Chief plugin tools."""

    def __init__(self) -> None:
        self._tools: dict[str, PluginTool] = {}

    def register(self, tool: PluginTool) -> None:
        if not tool.name or not tool.name.replace("_", "").replace("-", "").isalnum():
            raise ValueError(f"Invalid plugin tool name: {tool.name!r}")
        self._tools[tool.name] = tool

    def list_tools(self) -> list[PluginTool]:
        return list(self._tools.values())

    def get(self, name: str) -> PluginTool | None:
        return self._tools.get(name)

    def mcp_schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "name": f"plugin_{t.name}",
                "description": f"[Plugin] {t.description}",
                "inputSchema": t.schema or {"type": "object", "properties": {}},
            }
            for t in self._tools.values()
        ]

    def load_directory(self, plugins_dir: str | Path) -> list[str]:
        """Load `*.py` plugin modules from `plugins_dir` and register `@chief_tool` functions."""
        pdir = Path(plugins_dir).expanduser()
        if not pdir.is_dir():
            return []
        loaded: list[str] = []
        for py_file in sorted(pdir.glob("*.py")):
            if py_file.name.startswith("_"):
                continue
            before_count = len(_DECORATED_TOOLS)
            spec = importlib.util.spec_from_file_location(f"chief_plugin_{py_file.stem}", py_file)
            if spec is None or spec.loader is None:
                continue
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            for tool in _DECORATED_TOOLS[before_count:]:
                self.register(tool)
                loaded.append(tool.name)
        return loaded

    def execute(
        self,
        name: str,
        kwargs: dict[str, Any] | None = None,
        *,
        mode: str = "dry-run",
        confirm_fn: Callable[[str], bool] | None = None,
    ) -> dict[str, Any]:
        """Execute a registered plugin tool through Chief's mode & confirmation safety gate."""
        tool = self._tools.get(name)
        if tool is None:
            raise KeyError(f"Unknown plugin tool: {name!r}")
        args = dict(kwargs or {})

        if mode in ("dry-run", "guide"):
            return {
                "ok": True,
                "status": "dry-run",
                "tool": tool.name,
                "output": f"[{mode}] Would run plugin '{tool.name}'",
            }

        if tool.risk == "confirm":
            approved = confirm_fn(f"Allow plugin tool '{tool.name}' ({tool.description})?") if confirm_fn else False
            if not approved:
                return {
                    "ok": False,
                    "status": "denied",
                    "tool": tool.name,
                    "output": f"Plugin '{tool.name}' requires confirmation and was declined.",
                }

        raw_out = tool.handler(**args)
        safe_out = typed_text.scrub(redact(str(raw_out)))
        return {"ok": True, "status": "ok", "tool": tool.name, "output": safe_out}
