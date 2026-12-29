"""CHIEF 5.0 Floating 3D Iridescent Liquid-Glass Ribbon Orb Renderer & Placement Helper.

Inspired by sculpted translucent crystal spheres containing twisted 3D liquid-glass ribbons:
- Crystal-clear dark obsidian glass interior for high ribbon contrast
- Sculpted overlapping twisted 3D liquid ribbons in cobalt blue, neon violet-magenta,
  warm pearl-rose/peach refraction, and prismatic cyan edge dispersion
- Chromatic-dispersed outer glass rim + curved specular dome highlights + soft drop shadow
- Full support for all 7 interaction states (`idle`, `hover`, `working`, `listening`,
  `waiting`, `completed`, `error`) and `reduced_motion=True` static rendering
"""

from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ORB_THEMES: dict[str, dict[str, tuple[int, int, int]]] = {
    "iridescent-glass": {
        "primary": (56, 189, 248),    # Prismatic Cyan-Blue #38bdf8
        "mid": (59, 102, 246),        # Cobalt Electric Blue
        "secondary": (192, 68, 255),  # Neon Violet-Magenta
        "warm": (246, 168, 192),      # Warm Pearl Rose-Peach Refraction
        "core": (240, 249, 255),
    },
    "cyan-violet": {
        "primary": (34, 211, 238),    # Cyan #22d3ee
        "mid": (59, 130, 246),        # Electric Blue #3b82f6
        "secondary": (139, 92, 246),  # Violet #8b5cf6
        "warm": (236, 164, 210),
        "core": (224, 250, 255),
    },
    "arctic-blue": {
        "primary": (56, 189, 248),
        "mid": (14, 165, 233),
        "secondary": (99, 102, 241),
        "warm": (186, 230, 253),
        "core": (240, 249, 255),
    },
    "neon-prism": {
        "primary": (45, 212, 191),
        "mid": (99, 102, 241),
        "secondary": (217, 70, 239),
        "warm": (253, 186, 210),
        "core": (250, 245, 255),
    },
    "ultron-crimson": {
        "primary": (255, 62, 48),
        "mid": (220, 38, 38),
        "secondary": (168, 28, 72),
        "warm": (255, 178, 148),
        "core": (255, 236, 228),
    },
}

_STATE_ALIAS: dict[str, str] = {
    "thinking": "working",
    "hearing": "listening",
    "follow": "listening",
    "speaking": "listening",
    "paused": "waiting",
    "waiting_approval": "waiting",
    "starting": "waiting",
    "done": "completed",
}


def canonical_orb_state(state: str) -> str:
    s = str(state or "idle").strip().lower()
    return _STATE_ALIAS.get(s, s if s in ("idle", "hover", "working", "listening", "waiting", "completed", "error") else "idle")


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    u = max(0.0, min(1.0, float(t)))
    return (
        int(round(a[0] + (b[0] - a[0]) * u)),
        int(round(a[1] + (b[1] - a[1]) * u)),
        int(round(a[2] + (b[2] - a[2]) * u)),
    )


def _render_iridescent_ribbons_np(
    big: int,
    cy: float,
    r: float,
    th: float,
    pal: dict[str, tuple[int, int, int]],
    *,
    st: str,
    glow_k: float,
) -> Image.Image:
    """Fast vectorized sculpted 3D twisted liquid-glass ribbon shader inside the sphere."""
    cx = big / 2.0
    yy, xx = np.mgrid[0:big, 0:big].astype(np.float32)
    nx = (xx - cx) / max(1.0, r)
    ny = (yy - cy) / max(1.0, r)
    d2 = nx * nx + ny * ny
    inside = d2 <= 1.0
    nz = np.sqrt(np.clip(1.0 - d2, 0.0, 1.0))

    # Rotate coordinates gently in 3D space so ribbons swirl smoothly over time
    rot_z = 0.62 + (th * 0.55 if st == "working" else 0.12 * math.sin(th))
    rot_y = 0.35 + (0.28 * math.sin(th) if st in ("working", "hover") else 0.14 * math.cos(th))
    cz, sz = math.cos(rot_z), math.sin(rot_z)
    cy_r, sy_r = math.cos(rot_y), math.sin(rot_y)

    rx = nx * cz - ny * sz
    ry = nx * sz + ny * cz
    tx = rx * cy_r + nz * sy_r
    tz = -rx * sy_r + nz * cy_r

    # Sculpted 4-lobe twisted glass ribbon density field
    twist = tx * 2.6 + ry * 1.4 + 0.55 * np.sin(ry * 3.1 + th)
    f1 = np.exp(-((ry - 0.34 * np.sin(tx * 2.8 + th)) / 0.24) ** 2) * np.exp(-((tx + 0.08 * np.cos(twist)) / 0.88) ** 2)
    f2 = np.exp(-((ry + 0.30 * np.sin(tx * 2.5 - 0.8 + th)) / 0.22) ** 2) * np.exp(-((tx - 0.04) / 0.82) ** 2)
    f3 = np.exp(-((tx - 0.32 * np.sin(ry * 3.0 + 0.5 + th)) / 0.25) ** 2) * np.exp(-((ry) / 0.84) ** 2)
    f4 = np.exp(-((tx + 0.36 * np.cos(ry * 2.4 - th)) / 0.26) ** 2) * np.exp(-((ry + 0.06) / 0.80) ** 2)

    # Smooth ridge normals approximated via finite gradients for crisp liquid specular highlights
    field = (0.95 * f1 + 0.88 * f2 + 0.80 * f3 + 0.72 * f4) * (0.45 + 0.55 * nz)
    gy, gx = np.gradient(field)
    gnorm = np.sqrt(gx * gx + gy * gy + 0.06)
    nx_f = -gx / gnorm
    ny_f = -gy / gnorm
    nz_f = 0.245 / gnorm

    # Two studio lights: cool cyan-white top-right, warm peach-rose left
    l1 = np.clip(nx_f * 0.55 - ny_f * 0.65 + nz_f * 0.52, 0.0, 1.0)
    l2 = np.clip(-nx_f * 0.72 - ny_f * 0.28 + nz_f * 0.63, 0.0, 1.0)
    spec1 = np.power(l1, 7.0)
    spec2 = np.power(l2, 5.0)
    edge_ridge = np.clip(np.sqrt(gx * gx + gy * gy) * 7.5, 0.0, 1.0)

    c_pri = np.array(pal["primary"], dtype=np.float32)
    c_mid = np.array(pal["mid"], dtype=np.float32)
    c_sec = np.array(pal["secondary"], dtype=np.float32)
    c_warm = np.array(pal.get("warm", (246, 168, 192)), dtype=np.float32)
    c_core = np.array(pal["core"], dtype=np.float32)

    # Obsidian dark crystal interior base
    rgb = np.zeros((big, big, 3), dtype=np.float32)
    rgb[:, :, 0] = 6.0
    rgb[:, :, 1] = 8.0
    rgb[:, :, 2] = 18.0

    # Blend 4 sculpted iridescent ribbon lobes
    w_blue = np.clip((f1 * 0.85 + f2 * 0.65) * (0.65 + 0.35 * nz), 0.0, 1.0)[:, :, None]
    w_violet = np.clip((f3 * 0.85 + np.maximum(0.0, -ny) * f1 * 0.75) * (0.55 + 0.45 * nz), 0.0, 1.0)[:, :, None]
    w_warm = np.clip((f4 * 0.82 * np.clip(-nx * 0.9 + 0.55, 0.0, 1.0)), 0.0, 1.0)[:, :, None]
    w_cyan = np.clip(edge_ridge * field * (0.5 + 0.5 * np.clip(nx + 0.45, 0.0, 1.0)), 0.0, 1.0)[:, :, None]

    rgb += w_blue * c_mid * 0.95
    rgb += w_violet * c_sec * 0.90
    rgb += w_warm * c_warm * 0.82
    rgb += w_cyan * c_pri * 1.15
    rgb += (spec1[:, :, None] * c_core * 0.92 + spec2[:, :, None] * c_warm * 0.55) * (0.35 + 0.65 * np.clip(field, 0.0, 1.0))[:, :, None]

    # Fresnel chromatic glass rim dispersion (rose left, violet top/bottom, cyan-blue right)
    fresnel = np.power(np.clip(1.0 - nz, 0.0, 1.0), 3.2)
    ang_map = np.arctan2(ny, nx)
    rim_left = np.clip(-np.cos(ang_map), 0.0, 1.0)
    rim_right = np.clip(np.cos(ang_map), 0.0, 1.0)
    rim_vert = np.clip(np.abs(np.sin(ang_map)), 0.0, 1.0)
    rim_col = (
        rim_left[:, :, None] * c_warm
        + rim_right[:, :, None] * c_pri
        + rim_vert[:, :, None] * c_sec * 0.95
    )
    rgb += fresnel[:, :, None] * rim_col * (0.98 * min(1.3, glow_k))

    # Crisp glass dome specular glare on upper-left quadrant
    glare = np.exp(-(((nx + 0.34) / 0.28) ** 2 + ((ny + 0.42) / 0.14) ** 2)) * 0.52
    rgb += glare[:, :, None] * np.array([255.0, 255.0, 255.0], dtype=np.float32)

    # Anti-aliased sphere alpha mask
    dist = np.sqrt(d2)
    alpha_f = np.clip((1.015 - dist) / 0.032, 0.0, 1.0)
    alpha = (alpha_f * (232.0 + 23.0 * np.clip(field + fresnel * 0.5, 0.0, 1.0))).astype(np.uint8)
    alpha[~(dist <= 1.02)] = 0

    rgba = np.zeros((big, big, 4), dtype=np.uint8)
    rgba[:, :, :3] = np.clip(rgb, 0.0, 255.0).astype(np.uint8)
    rgba[:, :, 3] = alpha
    return Image.fromarray(rgba)


def glass_orb_frames(
    state: str = "idle",
    size: int = 96,
    n: int = 24,
    *,
    theme: str = "iridescent-glass",
    glow_intensity: float = 0.85,
    reduced_motion: bool = False,
    audio_level: float = 0.55,
) -> list[Image.Image]:
    """Pre-render sculpted 3D iridescent liquid-glass ribbon orb RGBA frames with transparent corners."""
    st = canonical_orb_state(state)
    pal = dict(ORB_THEMES.get(theme, ORB_THEMES["iridescent-glass"]))

    if st == "error":
        pal.update(primary=(251, 113, 133), mid=(225, 29, 72), secondary=(168, 85, 247), warm=(254, 205, 211))
    elif st == "completed":
        pal.update(primary=(52, 211, 153), mid=(34, 211, 238), secondary=(99, 102, 241), warm=(167, 243, 208))
    elif st == "waiting":
        pal.update(primary=(251, 191, 36), mid=(124, 99, 245), secondary=(168, 85, 247), warm=(253, 230, 138))

    glow_k = max(0.2, min(1.5, float(glow_intensity)))
    frame_count = 1 if reduced_motion else max(1, int(n))
    sz = max(32, int(size))
    big = min(224, max(96, sz * 2))
    cx = big / 2.0
    base_cy = big * 0.48
    base_r = big * (0.37 if st == "hover" else 0.345)
    frames: list[Image.Image] = []

    for i in range(frame_count):
        th = (2.0 * math.pi * i) / max(1, frame_count)
        bob = 0.0 if reduced_motion else math.sin(th) * big * (0.015 if st == "idle" else (0.022 if st == "hover" else 0.010))
        pulse = 0.0 if reduced_motion else math.sin(th * (2.0 if st == "working" else 1.0))
        cy = base_cy + bob
        r = base_r * (1.0 + (0.032 if st == "working" else (0.022 if st == "hover" else 0.012)) * pulse)

        canvas = Image.new("RGBA", (big, big), (0, 0, 0, 0))

        # 1) Soft ambient dual-tone violet/cyan halo (kept compact so corners stay alpha == 0)
        halo = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        hd = ImageDraw.Draw(halo)
        hr = r * (1.13 + 0.04 * abs(pulse))
        h_a = int(min(110, (56 if st != "hover" else 84) * glow_k))
        hd.ellipse((cx - hr - 3, cy - hr + 2, cx + hr - 3, cy + hr + 2), fill=pal["secondary"] + (h_a,))
        hd.ellipse((cx - hr + 3, cy - hr - 2, cx + hr + 3, cy + hr - 2), fill=pal["primary"] + (h_a,))
        canvas = Image.alpha_composite(canvas, halo.filter(ImageFilter.GaussianBlur(max(2.0, big * 0.035))))

        # 2) Subtle floating drop shadow underneath sphere
        sh = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh)
        srx = r * 0.68
        sry = r * 0.12
        sy = big * 0.90
        sd.ellipse((cx - srx, sy - sry, cx + srx, sy + sry), fill=(4, 6, 18, 95))
        canvas = Image.alpha_composite(canvas, sh.filter(ImageFilter.GaussianBlur(max(1.5, big * 0.02))))

        # 3) Sculpted 3D liquid-glass ribbon sphere
        sphere_img = _render_iridescent_ribbons_np(big, cy, r, th, pal, st=st, glow_k=glow_k)
        canvas = Image.alpha_composite(canvas, sphere_img)

        # 4) Crisp state overlays (minimal so the sculpted glass artwork shines)
        fx = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        fd = ImageDraw.Draw(fx)
        if st == "listening":
            spokes = 16
            lvl = max(0.3, min(1.0, float(audio_level)))
            for s_i in range(spokes):
                ang = (2.0 * math.pi * s_i / spokes) + th
                amp = 0.05 + 0.13 * lvl * abs(math.sin(th * 2.0 + s_i * 1.25))
                r1, r2 = r * 1.03, r * (1.06 + amp)
                fd.line(
                    (cx + r1 * math.cos(ang), cy + r1 * math.sin(ang), cx + r2 * math.cos(ang), cy + r2 * math.sin(ang)),
                    fill=(103, 232, 249, 230),
                    width=max(2, int(big * 0.013)),
                )
        elif st == "working":
            arc_start = math.degrees(th * 2.0) % 360.0
            fd.arc(
                (cx - r * 1.08, cy - r * 1.08, cx + r * 1.08, cy + r * 1.08),
                start=arc_start,
                end=arc_start + 125.0,
                fill=pal["primary"] + (225,),
                width=max(2, int(big * 0.016)),
            )
            fd.arc(
                (cx - r * 1.08, cy - r * 1.08, cx + r * 1.08, cy + r * 1.08),
                start=arc_start + 180.0,
                end=arc_start + 275.0,
                fill=pal["secondary"] + (210,),
                width=max(2, int(big * 0.014)),
            )
        elif st == "completed":
            fd.line(
                [(cx - r * 0.25, cy + r * 0.02), (cx - r * 0.06, cy + r * 0.22), (cx + r * 0.30, cy - r * 0.19)],
                fill=(236, 253, 245, 245),
                width=max(3, int(big * 0.032)),
                joint="curve",
            )
        elif st == "waiting":
            w_a = int(125 + 100 * (0.5 + 0.5 * math.sin(th)))
            fd.ellipse(
                (cx - r * 1.07, cy - r * 1.07, cx + r * 1.07, cy + r * 1.07),
                outline=(251, 191, 36, w_a),
                width=max(2, int(big * 0.015)),
            )
        elif st == "error":
            fd.ellipse(
                (cx - r * 1.07, cy - r * 1.07, cx + r * 1.07, cy + r * 1.07),
                outline=(251, 113, 133, 230),
                width=max(2, int(big * 0.016)),
            )

        canvas = Image.alpha_composite(canvas, fx)
        out = canvas.resize((sz, sz), Image.Resampling.LANCZOS)
        # Guarantee exact zero-alpha corners even after blur passes
        out.putpixel((0, 0), (0, 0, 0, 0))
        out.putpixel((sz - 1, 0), (0, 0, 0, 0))
        out.putpixel((0, sz - 1), (0, 0, 0, 0))
        out.putpixel((sz - 1, sz - 1), (0, 0, 0, 0))
        frames.append(out)
    return frames


def compute_safe_orb_position(
    saved_pos: list[int] | tuple[int, int] | None,
    size: int,
    monitors_bounds: list[tuple[int, int, int, int]] | None = None,
    *,
    margin: int = 24,
) -> tuple[int, int]:
    """Clamp orb position safely inside visible multi-monitor work area (defaults to top-right corner)."""
    bounds = list(monitors_bounds or [])
    if not bounds:
        bounds = [(0, 0, 1920, 1080)]
    min_x = min(b[0] for b in bounds)
    min_y = min(b[1] for b in bounds)
    max_x = max(b[2] for b in bounds)
    max_y = max(b[3] for b in bounds)
    sz = max(48, int(size))

    if isinstance(saved_pos, (list, tuple)) and len(saved_pos) == 2:
        sx, sy = int(saved_pos[0]), int(saved_pos[1])
        return (
            min(max(min_x, sx), max(min_x, max_x - sz)),
            min(max(min_y, sy), max(min_y, max_y - sz)),
        )

    p_x1, p_y1, p_x2, _p_y2 = bounds[0]
    return (max(p_x1 + margin, p_x2 - sz - margin), p_y1 + margin)
