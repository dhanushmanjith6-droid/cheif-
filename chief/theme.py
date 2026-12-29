"""CHIEF 5.0 Centralized Brand Theme Engine — Selen Cosmic Glass Default + Image Palette Extractor.

Default palette extracted directly from the user's `selen UI` reference theme:
- Cosmic Navy background: `#0f1d36` (void `#070e1d`)
- Luminous Ice Cyan: `#65b2e3` / `#79bfed`
- Amethyst Violet: `#777bc6` / `#7c87dc`
- Frosted glass borders & subtle specular inner glow
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class ThemePalette:
    name: str
    display_name: str
    bg: str
    void: str
    panel: str
    border: str
    accent: str
    accent_bright: str
    secondary: str
    text: str
    muted: str
    orb_theme: str
    pointer_primary: str
    pointer_secondary: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_css_vars(self) -> str:
        return (
            f"--acc:{self.accent};--acc-b:{self.accent_bright};--acc2:{self.secondary};"
            f"--bg:{self.bg};--void:{self.void};--panel:{self.panel};--line:{self.border};"
            f"--text:{self.text};--muted:{self.muted};"
        )


THEME_PRESETS: dict[str, ThemePalette] = {
    "selen-glass": ThemePalette(
        name="selen-glass",
        display_name="Selen Cosmic Glass",
        bg="#0f1d36",
        void="#070e1d",
        panel="linear-gradient(145deg,rgba(25,52,92,.58),rgba(46,42,94,.46))",
        border="rgba(121,191,237,.36)",
        accent="#65b2e3",
        accent_bright="#79bfed",
        secondary="#7c87dc",
        text="#eef6ff",
        muted="#9eb7d8",
        orb_theme="selen-glass",
        pointer_primary="#79bfed",
        pointer_secondary="#7c87dc",
    ),
    "dark": ThemePalette(
        name="dark",
        display_name="Obsidian Dark",
        bg="#060711",
        void="#03060d",
        panel="linear-gradient(145deg,rgba(20,24,42,.78),rgba(34,30,62,.68))",
        border="rgba(196,181,253,.24)",
        accent="#22d3ee",
        accent_bright="#67e8f9",
        secondary="#8b5cf6",
        text="#f1f5f9",
        muted="#a1a1b5",
        orb_theme="cyan-violet",
        pointer_primary="#22d3ee",
        pointer_secondary="#8b5cf6",
    ),
    "light": ThemePalette(
        name="light",
        display_name="Frosted Day",
        bg="#edf4fc",
        void="#dce8f7",
        panel="linear-gradient(145deg,rgba(255,255,255,.82),rgba(232,241,252,.78))",
        border="rgba(59,130,246,.28)",
        accent="#0284c7",
        accent_bright="#0ea5e9",
        secondary="#6366f1",
        text="#0f172a",
        muted="#475569",
        orb_theme="arctic-blue",
        pointer_primary="#0284c7",
        pointer_secondary="#6366f1",
    ),
    "ultron-crimson": ThemePalette(
        name="ultron-crimson",
        display_name="Ultron Crimson",
        bg="#0d0405",
        void="#070203",
        panel="linear-gradient(145deg,rgba(25,8,9,.78),rgba(42,10,12,.68))",
        border="rgba(255,42,31,.30)",
        accent="#ff2a1f",
        accent_bright="#ff6a3d",
        secondary="#e11d48",
        text="#fff1f2",
        muted="#c99ca0",
        orb_theme="ultron-crimson",
        pointer_primary="#ff2a1f",
        pointer_secondary="#ff6a3d",
    ),
}


def extract_palette_from_image(image_path: str | Path, *, name: str = "custom") -> ThemePalette:
    """Extract dominant dark background, luminous cyan/blue highlight & secondary violet accent from a logo/theme image."""
    im = Image.open(image_path).convert("RGB").resize((128, 128))
    arr = np.asarray(im, dtype=np.int32).reshape(-1, 3)
    luma = 0.299 * arr[:, 0] + 0.587 * arr[:, 1] + 0.114 * arr[:, 2]
    dark = arr[luma < 55]
    bg_rgb = dark.mean(axis=0).astype(int) if len(dark) else np.array([15, 29, 54])
    cyan = arr[(arr[:, 2] > 165) & (arr[:, 1] > 140)]
    violet = arr[(arr[:, 2] > 140) & (arr[:, 0] > 95) & (arr[:, 1] < 160)]
    acc_rgb = cyan.mean(axis=0).astype(int) if len(cyan) else np.array([101, 178, 227])
    acc_b = np.percentile(cyan, 85, axis=0).astype(int) if len(cyan) else np.array([121, 191, 237])
    sec_rgb = violet.mean(axis=0).astype(int) if len(violet) else np.array([124, 135, 220])
    bg_hex = "#%02x%02x%02x" % tuple(int(x) for x in bg_rgb)
    void_hex = "#%02x%02x%02x" % tuple(max(0, int(x * 0.55)) for x in bg_rgb)
    acc_hex = "#%02x%02x%02x" % tuple(int(x) for x in acc_rgb)
    acc_b_hex = "#%02x%02x%02x" % tuple(int(x) for x in acc_b)
    sec_hex = "#%02x%02x%02x" % tuple(int(x) for x in sec_rgb)
    return ThemePalette(
        name=name,
        display_name=f"Extracted ({name})",
        bg=bg_hex,
        void=void_hex,
        panel=f"linear-gradient(145deg,rgba({int(bg_rgb[0])+14},{int(bg_rgb[1])+22},{int(bg_rgb[2])+36},.58),rgba({int(sec_rgb[0]*0.38)},{int(sec_rgb[1]*0.32)},{int(sec_rgb[2]*0.46)},.46))",
        border=f"rgba({int(acc_b[0])},{int(acc_b[1])},{int(acc_b[2])},.36)",
        accent=acc_hex,
        accent_bright=acc_b_hex,
        secondary=sec_hex,
        text="#eef6ff",
        muted="#9eb7d8",
        orb_theme="selen-glass",
        pointer_primary=acc_b_hex,
        pointer_secondary=sec_hex,
    )


class ThemeManager:
    """Authoritative runtime theme configuration shared across HUD, Orb, Dropdown, Settings & Pointer."""

    def __init__(self, initial: str = "selen-glass") -> None:
        self._active: ThemePalette = THEME_PRESETS.get(initial, THEME_PRESETS["selen-glass"])

    @property
    def active(self) -> ThemePalette:
        return self._active

    def set_theme(self, name: str, *, custom: dict[str, str] | None = None) -> ThemePalette:
        key = str(name or "selen-glass").strip().lower()
        if key == "custom" and custom:
            base = THEME_PRESETS["selen-glass"]
            self._active = ThemePalette(
                name="custom",
                display_name="Custom Brand",
                bg=custom.get("bg", base.bg),
                void=custom.get("void", base.void),
                panel=custom.get("panel", base.panel),
                border=custom.get("border", base.border),
                accent=custom.get("accent", base.accent),
                accent_bright=custom.get("accent_bright", custom.get("accent", base.accent_bright)),
                secondary=custom.get("secondary", base.secondary),
                text=custom.get("text", base.text),
                muted=custom.get("muted", base.muted),
                orb_theme=custom.get("orb_theme", base.orb_theme),
                pointer_primary=custom.get("accent_bright", base.pointer_primary),
                pointer_secondary=custom.get("secondary", base.pointer_secondary),
            )
            return self._active
        self._active = THEME_PRESETS.get(key, THEME_PRESETS["selen-glass"])
        return self._active

    def list_themes(self) -> list[dict[str, Any]]:
        return [p.to_dict() for p in THEME_PRESETS.values()]
