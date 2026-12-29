"""CHIEF 5.0 Custom 3D Glass Icon Collection (24 Unified SVG Icons, Zero Emojis).

Every icon shares a cohesive frosted-glass aesthetic:
- Unified `viewBox="0 0 24 24"` geometry and balanced stroke weight
- Cyan (`#22d3ee`), electric blue (`#3b82f6`), and violet (`#8b5cf6`) gradients
- Subtle specular highlight rims for realistic glass depth
- Semantic status accents only where needed (emerald `#34d399` success, amber `#fbbf24` approval,
  coral-rose `#fb7185` stop/error)
- Optional PNG rendering via `resvg_py` (with crisp Pillow vector fallback) for native Windows menus/tray
"""

from __future__ import annotations

import io
import re
from typing import Any

from PIL import Image, ImageDraw

REQUIRED_ICON_NAMES: tuple[str, ...] = (
    "chief_core",
    "start_task",
    "chat",
    "voice",
    "ai_pointer",
    "screen_vision",
    "computer_control",
    "browser",
    "files",
    "coding",
    "memory",
    "history",
    "settings",
    "security",
    "connected_apps",
    "pause",
    "resume",
    "emergency_stop",
    "success",
    "error",
    "waiting_approval",
    "api_config",
    "model_selector",
    "api_status",
    "word",
    "excel",
    "powerpoint",
    "research",
    "calendar",
    "tasks",
)

# Inner SVG vector primitives crafted inside a 24x24 glass tile frame.
# Gradient IDs `g_bg`, `g_main`, `g_rim`, `g_ok`, `g_warn`, `g_err` are injected uniquely per call.
_ICON_BODY: dict[str, tuple[str, str]] = {
    "chief_core": (
        "g_main",
        '<circle cx="12" cy="12" r="7.4" fill="url(#{p}g_main)" fill-opacity=".22" stroke="url(#{p}g_main)" stroke-width="1.5"/>'
        '<ellipse cx="12" cy="12" rx="9.6" ry="3.8" transform="rotate(-24 12 12)" fill="none" stroke="#22d3ee" stroke-opacity=".85" stroke-width="1.2"/>'
        '<circle cx="12" cy="12" r="2.8" fill="#e0faff"/>'
        '<path d="M8.2 7.5a5.8 5.8 0 0 1 6.2-1" stroke="#fff" stroke-opacity=".65" stroke-width="1.1" stroke-linecap="round" fill="none"/>',
    ),
    "start_task": (
        "g_main",
        '<rect x="3.5" y="3.5" width="17" height="17" rx="5.5" fill="url(#{p}g_main)" fill-opacity=".18" stroke="url(#{p}g_rim)" stroke-width="1.3"/>'
        '<path d="M9.6 8.2L16.4 12l-6.8 3.8V8.2z" fill="#e0faff" stroke="#22d3ee" stroke-width=".9" stroke-linejoin="round"/>'
        '<path d="M6.5 5.8h7" stroke="#fff" stroke-opacity=".45" stroke-width="1" stroke-linecap="round"/>',
    ),
    "chat": (
        "g_main",
        '<path d="M5 6.8A3.3 3.3 0 0 1 8.3 3.5h7.4A3.3 3.3 0 0 1 19 6.8v6.1a3.3 3.3 0 0 1-3.3 3.3H11l-3.7 3.3v-3.3A2.8 2.8 0 0 1 5 13.4V6.8z" '
        'fill="url(#{p}g_main)" fill-opacity=".22" stroke="url(#{p}g_rim)" stroke-width="1.35" stroke-linejoin="round"/>'
        '<circle cx="9.2" cy="10" r="1.1" fill="#e0faff"/><circle cx="12" cy="10" r="1.1" fill="#67e8f9"/><circle cx="14.8" cy="10" r="1.1" fill="#c4b5fd"/>',
    ),
    "voice": (
        "g_main",
        '<rect x="9" y="3.5" width="6" height="10.2" rx="3" fill="url(#{p}g_main)" fill-opacity=".30" stroke="url(#{p}g_rim)" stroke-width="1.35"/>'
        '<path d="M6 11.4a6 6 0 0 0 12 0M12 17.4V20.5M9 20.5h6" stroke="#67e8f9" stroke-width="1.4" stroke-linecap="round" fill="none"/>'
        '<path d="M10.7 6.5h2.6" stroke="#fff" stroke-opacity=".7" stroke-width="1" stroke-linecap="round"/>',
    ),
    "ai_pointer": (
        "g_main",
        '<path d="M5.2 3.8l13.4 8.1-6.1 1.3-2.2 6.2-5.1-15.6z" fill="url(#{p}g_main)" fill-opacity=".34" stroke="url(#{p}g_rim)" stroke-width="1.35" stroke-linejoin="round"/>'
        '<circle cx="18.2" cy="6.2" r="2.1" fill="none" stroke="#22d3ee" stroke-width="1.2" stroke-opacity=".9"/>'
        '<path d="M6.8 6l4.6 2.8" stroke="#fff" stroke-opacity=".65" stroke-width="1" stroke-linecap="round"/>',
    ),
    "screen_vision": (
        "g_main",
        '<rect x="3" y="4.5" width="18" height="13" rx="3" fill="url(#{p}g_main)" fill-opacity=".18" stroke="url(#{p}g_rim)" stroke-width="1.3"/>'
        '<path d="M7.2 11s2.1-3.1 4.8-3.1 4.8 3.1 4.8 3.1-2.1 3.1-4.8 3.1S7.2 11 7.2 11z" fill="none" stroke="#67e8f9" stroke-width="1.3"/>'
        '<circle cx="12" cy="11" r="1.5" fill="#e0faff"/><path d="M8.5 20h7" stroke="#8b5cf6" stroke-width="1.4" stroke-linecap="round"/>',
    ),
    "computer_control": (
        "g_main",
        '<rect x="3" y="4" width="18" height="12.5" rx="2.8" fill="url(#{p}g_main)" fill-opacity=".20" stroke="url(#{p}g_rim)" stroke-width="1.3"/>'
        '<path d="M12 16.5v3.2M8 19.7h8" stroke="#67e8f9" stroke-width="1.4" stroke-linecap="round"/>'
        '<path d="M7.5 11.4l2.2-2.2 2 1.8 3.5-3.6" fill="none" stroke="#c4b5fd" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round"/>'
        '<circle cx="15.2" cy="7.4" r="1.1" fill="#e0faff"/>',
    ),
    "browser": (
        "g_main",
        '<circle cx="12" cy="12" r="8.4" fill="url(#{p}g_main)" fill-opacity=".20" stroke="url(#{p}g_rim)" stroke-width="1.35"/>'
        '<ellipse cx="12" cy="12" rx="3.9" ry="8.4" fill="none" stroke="#67e8f9" stroke-width="1.15"/>'
        '<path d="M4.2 9.4h15.6M4.2 14.6h15.6" stroke="#c4b5fd" stroke-opacity=".85" stroke-width="1.1"/>',
    ),
    "files": (
        "g_main",
        '<path d="M3.5 7.5A2.5 2.5 0 0 1 6 5h4l2 2.2h6A2.5 2.5 0 0 1 20.5 9.7v7.5A2.5 2.5 0 0 1 18 19.7H6a2.5 2.5 0 0 1-2.5-2.5V7.5z" '
        'fill="url(#{p}g_main)" fill-opacity=".24" stroke="url(#{p}g_rim)" stroke-width="1.35" stroke-linejoin="round"/>'
        '<path d="M6.8 12.2h10.4M6.8 15.2h6.4" stroke="#e0faff" stroke-opacity=".7" stroke-width="1.15" stroke-linecap="round"/>',
    ),
    "coding": (
        "g_main",
        '<rect x="3" y="4.2" width="18" height="15.6" rx="3.4" fill="url(#{p}g_main)" fill-opacity=".20" stroke="url(#{p}g_rim)" stroke-width="1.3"/>'
        '<path d="M8.8 9.2L5.9 12l2.9 2.8M15.2 9.2l2.9 2.8-2.9 2.8M13.1 8.5l-2.2 7" fill="none" stroke="#67e8f9" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    "memory": (
        "g_main",
        '<path d="M9.5 4.8a3.2 3.2 0 0 0-3.2 3.2v.4a3 3 0 0 0-.2 5.4A3.2 3.2 0 0 0 9.5 19h1.2V4.8H9.5z" fill="url(#{p}g_main)" fill-opacity=".24" stroke="#22d3ee" stroke-width="1.25"/>'
        '<path d="M14.5 4.8a3.2 3.2 0 0 1 3.2 3.2v.4a3 3 0 0 1 .2 5.4A3.2 3.2 0 0 1 14.5 19h-1.2V4.8h1.2z" fill="url(#{p}g_main)" fill-opacity=".24" stroke="#a78bfa" stroke-width="1.25"/>'
        '<circle cx="12" cy="12" r="1.4" fill="#e0faff"/>',
    ),
    "history": (
        "g_main",
        '<path d="M4.6 12a7.6 7.6 0 1 0 2.3-5.4L4.6 8.8" fill="none" stroke="url(#{p}g_rim)" stroke-width="1.45" stroke-linecap="round"/>'
        '<path d="M4.5 5.4v3.5h3.5" fill="none" stroke="#67e8f9" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round"/>'
        '<circle cx="12.2" cy="12" r="5.6" fill="url(#{p}g_main)" fill-opacity=".16"/>'
        '<path d="M12.2 8.7V12l2.6 1.7" fill="none" stroke="#e0faff" stroke-width="1.4" stroke-linecap="round"/>',
    ),
    "settings": (
        "g_main",
        '<path d="M12 3.6l1.8 1.5 2.3-.3 1 2.1 2.1 1-.3 2.3L20.4 12l-1.5 1.8.3 2.3-2.1 1-1 2.1-2.3-.3L12 20.4l-1.8-1.5-2.3.3-1-2.1-2.1-1 .3-2.3L3.6 12l1.5-1.8-.3-2.3 2.1-1 1-2.1 2.3.3L12 3.6z" '
        'fill="url(#{p}g_main)" fill-opacity=".20" stroke="url(#{p}g_rim)" stroke-width="1.25" stroke-linejoin="round"/>'
        '<circle cx="12" cy="12" r="3" fill="none" stroke="#e0faff" stroke-width="1.4"/>',
    ),
    "security": (
        "g_main",
        '<path d="M12 3.2l7 2.8v5.5c0 4.6-2.9 7.8-7 9.4-4.1-1.6-7-4.8-7-9.4V6l7-2.8z" '
        'fill="url(#{p}g_main)" fill-opacity=".25" stroke="url(#{p}g_rim)" stroke-width="1.35" stroke-linejoin="round"/>'
        '<path d="M9.1 12.1l2.1 2.1 3.9-4.1" fill="none" stroke="#e0faff" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    "connected_apps": (
        "g_main",
        '<rect x="3.8" y="3.8" width="6.8" height="6.8" rx="2.1" fill="url(#{p}g_main)" fill-opacity=".28" stroke="#22d3ee" stroke-width="1.25"/>'
        '<rect x="13.4" y="3.8" width="6.8" height="6.8" rx="2.1" fill="url(#{p}g_main)" fill-opacity=".22" stroke="#8b5cf6" stroke-width="1.25"/>'
        '<rect x="3.8" y="13.4" width="6.8" height="6.8" rx="2.1" fill="url(#{p}g_main)" fill-opacity=".22" stroke="#3b82f6" stroke-width="1.25"/>'
        '<circle cx="16.8" cy="16.8" r="3.4" fill="url(#{p}g_main)" fill-opacity=".35" stroke="#67e8f9" stroke-width="1.25"/>',
    ),
    "pause": (
        "g_main",
        '<circle cx="12" cy="12" r="8.5" fill="url(#{p}g_main)" fill-opacity=".20" stroke="url(#{p}g_rim)" stroke-width="1.35"/>'
        '<rect x="8.8" y="8.2" width="2.5" height="7.6" rx="1" fill="#e0faff"/>'
        '<rect x="12.7" y="8.2" width="2.5" height="7.6" rx="1" fill="#a5f3fc"/>',
    ),
    "resume": (
        "g_ok",
        '<circle cx="12" cy="12" r="8.5" fill="url(#{p}g_ok)" fill-opacity=".20" stroke="url(#{p}g_ok)" stroke-width="1.35"/>'
        '<path d="M10 8.2L16.2 12 10 15.8V8.2z" fill="#d1fae5" stroke="#34d399" stroke-width=".9" stroke-linejoin="round"/>',
    ),
    "emergency_stop": (
        "g_err",
        '<path d="M7.9 3.6h8.2l4.3 4.3v8.2l-4.3 4.3H7.9l-4.3-4.3V7.9l4.3-4.3z" fill="url(#{p}g_err)" fill-opacity=".26" stroke="#fb7185" stroke-width="1.4" stroke-linejoin="round"/>'
        '<rect x="8.7" y="8.7" width="6.6" height="6.6" rx="1.4" fill="#ffe4e6"/>',
    ),
    "success": (
        "g_ok",
        '<circle cx="12" cy="12" r="8.5" fill="url(#{p}g_ok)" fill-opacity=".22" stroke="#34d399" stroke-width="1.4"/>'
        '<path d="M8.1 12.2l2.6 2.6 5.2-5.4" fill="none" stroke="#ecfdf5" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    "error": (
        "g_err",
        '<path d="M12 3.8l8.4 15.2a1.2 1.2 0 0 1-1.1 1.8H4.7a1.2 1.2 0 0 1-1.1-1.8L12 3.8z" fill="url(#{p}g_err)" fill-opacity=".25" stroke="#fb7185" stroke-width="1.35" stroke-linejoin="round"/>'
        '<path d="M12 9.4v4.4" stroke="#ffe4e6" stroke-width="1.6" stroke-linecap="round"/><circle cx="12" cy="16.8" r="1" fill="#ffe4e6"/>',
    ),
    "waiting_approval": (
        "g_warn",
        '<circle cx="12" cy="12" r="8.5" fill="url(#{p}g_warn)" fill-opacity=".20" stroke="#fbbf24" stroke-width="1.35"/>'
        '<path d="M12 7.4V12l3.1 2" fill="none" stroke="#fef3c7" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>'
        '<circle cx="17.8" cy="6.2" r="2.2" fill="#fbbf24" stroke="#111827" stroke-width=".9"/>',
    ),
    "api_config": (
        "g_main",
        '<circle cx="8.2" cy="12" r="3.8" fill="url(#{p}g_main)" fill-opacity=".28" stroke="url(#{p}g_rim)" stroke-width="1.35"/>'
        '<circle cx="8.2" cy="12" r="1.2" fill="#e0faff"/>'
        '<path d="M12 12h8.2M17.2 12v3M19.8 12v2.1" stroke="#67e8f9" stroke-width="1.5" stroke-linecap="round"/>',
    ),
    "model_selector": (
        "g_main",
        '<path d="M12 3.6l7.8 4.4-7.8 4.4-7.8-4.4L12 3.6z" fill="url(#{p}g_main)" fill-opacity=".35" stroke="#67e8f9" stroke-width="1.25" stroke-linejoin="round"/>'
        '<path d="M4.2 12l7.8 4.4 7.8-4.4" fill="none" stroke="#3b82f6" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round"/>'
        '<path d="M4.2 16l7.8 4.4 7.8-4.4" fill="none" stroke="#a78bfa" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    "api_status": (
        "g_ok",
        '<circle cx="12" cy="12" r="3.2" fill="#e0faff" stroke="#22d3ee" stroke-width="1.2"/>'
        '<path d="M6.8 17.2a7.3 7.3 0 0 1 0-10.4M17.2 6.8a7.3 7.3 0 0 1 0 10.4" fill="none" stroke="url(#{p}g_ok)" stroke-width="1.4" stroke-linecap="round"/>'
        '<path d="M9.1 14.9a4.1 4.1 0 0 1 0-5.8M14.9 9.1a4.1 4.1 0 0 1 0 5.8" fill="none" stroke="#67e8f9" stroke-width="1.3" stroke-linecap="round"/>',
    ),
    "word": (
        "g_main",
        '<rect x="4" y="3.5" width="16" height="17" rx="3" fill="url(#{p}g_main)" fill-opacity=".22" stroke="#79bfed" stroke-width="1.3"/>'
        '<path d="M7.5 8.5l1.6 7 2.9-5.2 2.9 5.2 1.6-7" fill="none" stroke="#eef6ff" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    "excel": (
        "g_ok",
        '<rect x="4" y="3.5" width="16" height="17" rx="3" fill="url(#{p}g_ok)" fill-opacity=".18" stroke="#65b2e3" stroke-width="1.3"/>'
        '<path d="M8.5 8.2l7 7.6M15.5 8.2l-7 7.6" fill="none" stroke="#d1fae5" stroke-width="1.5" stroke-linecap="round"/>'
        '<path d="M4.5 12h15" stroke="#79bfed" stroke-opacity=".35" stroke-width="1"/>',
    ),
    "powerpoint": (
        "g_warn",
        '<rect x="4" y="3.5" width="16" height="17" rx="3" fill="url(#{p}g_warn)" fill-opacity=".20" stroke="#7c87dc" stroke-width="1.3"/>'
        '<path d="M9.5 16V8h3.3a2.4 2.4 0 0 1 0 4.8H9.5" fill="none" stroke="#fde68a" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
    "research": (
        "g_main",
        '<circle cx="10.5" cy="10.5" r="5.6" fill="url(#{p}g_main)" fill-opacity=".20" stroke="#79bfed" stroke-width="1.4"/>'
        '<path d="M14.8 14.8l4.8 4.8" stroke="#7c87dc" stroke-width="1.8" stroke-linecap="round"/>'
        '<path d="M8.5 9.2h4" stroke="#eef6ff" stroke-opacity=".65" stroke-width="1" stroke-linecap="round"/>',
    ),
    "calendar": (
        "g_main",
        '<rect x="3.5" y="5" width="17" height="15.5" rx="3" fill="url(#{p}g_main)" fill-opacity=".20" stroke="#79bfed" stroke-width="1.3"/>'
        '<path d="M3.5 9.5h17M8 3.2v3.2M16 3.2v3.2" stroke="#eef6ff" stroke-width="1.3" stroke-linecap="round"/>'
        '<circle cx="9" cy="14" r="1.2" fill="#79bfed"/><circle cx="15" cy="14" r="1.2" fill="#7c87dc"/>',
    ),
    "tasks": (
        "g_main",
        '<rect x="4" y="4" width="16" height="16" rx="3.2" fill="url(#{p}g_main)" fill-opacity=".20" stroke="#79bfed" stroke-width="1.3"/>'
        '<path d="M7.8 9.2l1.6 1.6 2.8-2.8M13.8 9.6h2.6M7.8 14.8l1.6 1.6 2.8-2.8M13.8 15.2h2.6" fill="none" stroke="#eef6ff" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>',
    ),
}


def _defs_block(prefix: str) -> str:
    return (
        "<defs>"
        f'<linearGradient id="{prefix}g_main" x1="0" y1="0" x2="24" y2="24" gradientUnits="userSpaceOnUse">'
        '<stop offset="0%" stop-color="#22d3ee"/>'
        '<stop offset="52%" stop-color="#3b82f6"/>'
        '<stop offset="100%" stop-color="#8b5cf6"/>'
        "</linearGradient>"
        f'<linearGradient id="{prefix}g_rim" x1="2" y1="2" x2="22" y2="22" gradientUnits="userSpaceOnUse">'
        '<stop offset="0%" stop-color="#a5f3fc"/>'
        '<stop offset="50%" stop-color="#60a5fa"/>'
        '<stop offset="100%" stop-color="#c4b5fd"/>'
        "</linearGradient>"
        f'<linearGradient id="{prefix}g_ok" x1="0" y1="0" x2="24" y2="24" gradientUnits="userSpaceOnUse">'
        '<stop offset="0%" stop-color="#34d399"/><stop offset="100%" stop-color="#22d3ee"/>'
        "</linearGradient>"
        f'<linearGradient id="{prefix}g_warn" x1="0" y1="0" x2="24" y2="24" gradientUnits="userSpaceOnUse">'
        '<stop offset="0%" stop-color="#fde68a"/><stop offset="100%" stop-color="#f59e0b"/>'
        "</linearGradient>"
        f'<linearGradient id="{prefix}g_err" x1="0" y1="0" x2="24" y2="24" gradientUnits="userSpaceOnUse">'
        '<stop offset="0%" stop-color="#fb7185"/><stop offset="100%" stop-color="#e11d48"/>'
        "</linearGradient>"
        "</defs>"
    )


def get_icon_svg(name: str, *, size: int = 20, cls: str = "g-ico", uid_prefix: str = "") -> str:
    """Return a standalone crisp 3D glass inline SVG for `name`."""
    key = str(name or "").strip().lower()
    if key not in _ICON_BODY:
        key = "chief_core"
    pref = re.sub(r"[^a-zA-Z0-9_]", "_", uid_prefix or f"ci_{key}_")
    _grad_key, body_tmpl = _ICON_BODY[key]
    body = body_tmpl.format(p=pref)
    sz = max(12, min(128, int(size)))
    return (
        f'<svg class="{cls}" width="{sz}" height="{sz}" viewBox="0 0 24 24" '
        f'fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
        f"{_defs_block(pref)}{body}</svg>"
    )


def get_icon_catalog_json(*, size: int = 20) -> dict[str, str]:
    """Return all 24 custom 3D glass SVG icons keyed by canonical name."""
    return {name: get_icon_svg(name, size=size, uid_prefix=f"g_{name}_") for name in REQUIRED_ICON_NAMES}


GLASS_ICONS: dict[str, str] = get_icon_catalog_json(size=20)


def render_glass_icon_png(name: str, size: int = 24) -> Image.Image:
    """Rasterize a glass SVG icon to an RGBA Pillow image (using `resvg_py` when installed)."""
    svg = get_icon_svg(name, size=max(16, int(size)))
    try:
        import resvg_py

        png_bytes = resvg_py.svg_to_bytes(svg_string=svg, width=int(size), height=int(size))
        return Image.open(io.BytesIO(png_bytes)).convert("RGBA")
    except Exception:
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        pad = max(2, size // 8)
        d.ellipse((pad, pad, size - pad, size - pad), fill=(34, 211, 238, 60), outline=(139, 92, 246, 220), width=max(1, size // 12))
        c = size // 2
        r = max(2, size // 5)
        d.ellipse((c - r, c - r, c + r, c + r), fill=(224, 250, 255, 235))
        return img


def get_icon_css() -> str:
    """Lightweight GPU-accelerated CSS for 3D depth, active glow & reduced-motion support."""
    return (
        ".g-ico-wrap{display:inline-grid;place-items:center;width:30px;height:30px;border-radius:10px;"
        "background:linear-gradient(145deg,rgba(34,211,238,.16),rgba(139,92,246,.14));"
        "border:1px solid rgba(125,211,252,.28);"
        "box-shadow:inset 0 1px 0 rgba(255,255,255,.28),0 4px 12px rgba(2,8,23,.45);"
        "transform:perspective(120px) translateZ(0);transition:transform .18s ease,box-shadow .18s ease,border-color .18s ease;}"
        ".g-ico{display:block;filter:drop-shadow(0 0 6px rgba(34,211,238,.35));}"
        "button:hover .g-ico-wrap,.active .g-ico-wrap{transform:perspective(120px) translateY(-1px) rotateX(6deg) scale(1.06);"
        "border-color:rgba(34,211,238,.72);box-shadow:inset 0 1px 0 rgba(255,255,255,.45),0 0 16px rgba(56,189,248,.42);}"
        "@media (prefers-reduced-motion:reduce){.g-ico-wrap,.g-ico{transition:none!important;transform:none!important;}}"
    )
