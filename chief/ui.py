"""Chief v2.0 Unified Single-Window Modern Dark Glassmorphic HUD.

Everything inside ONE clean window (zero legacy grey Win32 comboboxes, zero multiple popups):
- Custom dark pill dropdowns (`ModernDropdown`) for Mode, Model, Decider, and Indian Neural Voice
- Inline "Hey Chief" wake bar with live 12-bar mic meter + Speak toggle + Indian Voice selector
- 4 in-window tabs: Command & Screen | Art Studio | History | Privacy & Notes
- Start/Stop Voice button (`🎤 Voice` <-> red `⏹ Stop & Send`)
- Always-on-top compact floating `BackgroundStopBar` shown ONLY when minimized / acting in background
- Single-instance auto-focus + guaranteed foreground visibility + global hotkeys
"""

from __future__ import annotations

import ctypes
import os
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext

import pyperclip
from PIL import Image, ImageTk

from . import CHIEF_VERSION
from .executor import ChiefEngine, open_in_adobe, paste_image_into_paint, paste_image_into_paint3d
from .providers import DECIDER_CATALOG, PROVIDER_MODELS, normalize_spec, prewarm_connections, select_best_model
from .router import MODES, route_step, split_commands
from .server import GlobalHotkeyManager
from .storage import (
    DATA_DIR,
    AppNotesStore,
    HistoryStore,
    RotatingLog,
    ShareConsentStore,
    TaskRecord,
    build_diagnostic_report,
    redact_secrets,
)
from .voice import INDIAN_VOICES, ChiefTTS, WakeListener, prewarm_stt

WDA_EXCLUDEFROMCAPTURE = 0x11

# Ultron Obsidian-Crimson Palette (matching Chief v3.0 Holographic HUD)
BG_ROOT = "#070203"
BG_SURFACE = "#140506"
BG_CARD = "#1D080A"
BG_PILL = "#290D0F"
BG_PILL_HOVER = "#3D1316"
BORDER = "#4D171A"
FG_PRIMARY = "#FFE8E4"
FG_MUTED = "#C49A95"
ACCENT_BLUE = "#D9261C"
ACCENT_SKY = "#FF3B2E"
ACCENT_GOLD = "#FF6B3D"
ACCENT_TEAL = "#991B1B"
ACCENT_GREEN = "#B91C1C"
ACCENT_RED = "#FF2A1F"


def _exclude_hwnd(win: tk.Misc) -> None:
    if os.name != "nt":
        return
    try:
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
    except Exception:
        pass


def _pill_button(
    parent: tk.Widget,
    text: str,
    command,
    *,
    bg: str = BG_PILL,
    hover: str = BG_PILL_HOVER,
    fg: str = FG_PRIMARY,
    padx: int = 11,
    pady: int = 5,
    font_size: int = 9,
) -> tk.Button:
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=hover,
        activeforeground="#FFFFFF",
        relief="flat",
        bd=0,
        padx=padx,
        pady=pady,
        cursor="hand2",
        font=("Segoe UI", int(font_size), "bold"),
    )
    btn.bind("<Enter>", lambda _e: btn.configure(bg=hover))
    btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
    return btn


class ModernDropdown(tk.Frame):
    """Sleek dark pill dropdown with borderless floating menu (zero legacy Win32 grey chrome)."""

    def __init__(
        self,
        parent: tk.Widget,
        *,
        label: str,
        variable: tk.StringVar,
        values: list[str] | tuple[str, ...],
        width_chars: int = 15,
        accent: str = ACCENT_SKY,
        on_change=None,
    ) -> None:
        super().__init__(parent, bg=BG_PILL, highlightbackground=BORDER, highlightthickness=1)
        self.variable = variable
        self.values = list(values)
        self.accent = accent
        self.on_change = on_change
        self._popup: tk.Toplevel | None = None

        self._pre = tk.Label(self, text=f"{label} ", bg=BG_PILL, fg=FG_MUTED, font=("Segoe UI", 8, "bold"), padx=4, pady=4)
        self._pre.pack(side="left")
        self._val = tk.Label(self, text=self._fmt(variable.get()), bg=BG_PILL, fg=FG_PRIMARY, font=("Segoe UI", 9, "bold"), width=width_chars, anchor="w", pady=4)
        self._val.pack(side="left")
        self._arr = tk.Label(self, text="▾", bg=BG_PILL, fg=accent, font=("Segoe UI", 9, "bold"), padx=6, pady=4)
        self._arr.pack(side="right")

        for w in (self, self._pre, self._val, self._arr):
            w.configure(cursor="hand2")
            w.bind("<Button-1>", self._toggle)
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
        variable.trace_add("write", lambda *_: self._val.config(text=self._fmt(variable.get())))

    @staticmethod
    def _fmt(v: str) -> str:
        s = str(v or "")
        return s[:20] + "…" if len(s) > 22 else s

    def _enter(self, _e=None) -> None:
        self.configure(bg=BG_PILL_HOVER, highlightbackground=self.accent)
        for w in (self._pre, self._val, self._arr):
            w.configure(bg=BG_PILL_HOVER)

    def _leave(self, _e=None) -> None:
        self.configure(bg=BG_PILL, highlightbackground=BORDER)
        for w in (self._pre, self._val, self._arr):
            w.configure(bg=BG_PILL)

    def _close(self, _e=None) -> None:
        if self._popup is not None:
            try:
                self._popup.destroy()
            except Exception:
                pass
            self._popup = None

    def _toggle(self, _e=None) -> None:
        if self._popup is not None and self._popup.winfo_exists():
            self._close()
            return
        pop = tk.Toplevel(self)
        pop.overrideredirect(True)
        pop.attributes("-topmost", True)
        pop.configure(bg=BORDER)
        self._popup = pop
        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height() + 4
        w = max(self.winfo_width(), 210)
        h = min(300, len(self.values) * 30 + 12)
        pop.geometry(f"{w}x{h}+{x}+{y}")

        inner = tk.Frame(pop, bg="#140506", padx=4, pady=4)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        canvas = tk.Canvas(inner, bg="#140506", highlightthickness=0, bd=0)
        canvas.pack(side="left", fill="both", expand=True)
        if len(self.values) > 9:
            sb = tk.Scrollbar(inner, orient="vertical", command=canvas.yview, width=8)
            sb.pack(side="right", fill="y")
            canvas.configure(yscrollcommand=sb.set)
        lf = tk.Frame(canvas, bg="#140506")
        wid = canvas.create_window((0, 0), window=lf, anchor="nw")
        lf.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(wid, width=e.width))

        cur = self.variable.get()
        for val in self.values:
            sel = val == cur
            rbg, rfg = ("#3B1113" if sel else "#140506"), (self.accent if sel else FG_PRIMARY)
            lbl = tk.Label(lf, text=("✓ " if sel else "   ") + val, bg=rbg, fg=rfg, font=("Segoe UI", 9, "bold" if sel else "normal"), anchor="w", padx=8, pady=5, cursor="hand2")
            lbl.pack(fill="x", pady=1)
            lbl.bind("<Enter>", lambda _e, wl=lbl: wl.configure(bg="#2E0E10", fg="#FFFFFF"))
            lbl.bind("<Leave>", lambda _e, wl=lbl, b0=rbg, f0=rfg: wl.configure(bg=b0, fg=f0))
            lbl.bind("<Button-1>", lambda _e, v=val: self._choose(v))

        pop.bind("<FocusOut>", self._close)
        pop.bind("<Escape>", self._close)
        pop.focus_force()

    def _choose(self, value: str) -> None:
        self.variable.set(value)
        self._close()
        if self.on_change:
            self.on_change(value)


class BackgroundStopBar:
    """Compact always-on-top floating STOP bar shown ONLY while Chief runs in the background."""

    def __init__(self, root: tk.Tk, *, on_stop, on_toggle_mic, on_show) -> None:
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=BORDER)
        sw = root.winfo_screenwidth()
        self.win.geometry(f"345x44+{max(16, sw - 365)}+16")

        inner = tk.Frame(self.win, bg=BG_SURFACE, padx=10, pady=6)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        self._drag = (0, 0)
        self.dot = tk.Canvas(inner, width=10, height=10, bg=BG_SURFACE, highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 6))
        self._dot_id = self.dot.create_oval(1, 1, 9, 9, fill="#22C55E", outline="")
        self.status_var = tk.StringVar(value="Chief · Background")
        lbl = tk.Label(inner, textvariable=self.status_var, bg=BG_SURFACE, fg=FG_PRIMARY, font=("Segoe UI", 9, "bold"), anchor="w")
        lbl.pack(side="left", fill="x", expand=True)
        for w in (inner, self.dot, lbl):
            w.bind("<Button-1>", lambda e: setattr(self, "_drag", (e.x_root - self.win.winfo_x(), e.y_root - self.win.winfo_y())))
            w.bind("<B1-Motion>", lambda e: self.win.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}"))

        _pill_button(inner, "■ STOP", on_stop, bg=ACCENT_RED, hover="#EF4444", padx=10, pady=3, font_size=9).pack(side="right")
        self.mic_btn = _pill_button(inner, "🎙 Mute", on_toggle_mic, bg=BG_PILL, padx=8, pady=3, font_size=8)
        self.mic_btn.pack(side="right", padx=(0, 5))
        _pill_button(inner, "⬆ Open", on_show, bg=ACCENT_BLUE, hover="#3B82F6", padx=8, pady=3, font_size=8).pack(side="right", padx=(0, 5))
        _exclude_hwnd(self.win)
        self.win.withdraw()

    def show(self, label: str, color: str = "#22C55E", mic_on: bool = True) -> None:
        self.status_var.set(str(label)[:22])
        self.dot.itemconfig(self._dot_id, fill=color)
        self.mic_btn.config(text="🎙 Mute" if mic_on else "🎙 Mic OFF")
        self.win.deiconify()
        self.win.lift()

    def hide(self) -> None:
        try:
            self.win.withdraw()
        except Exception:
            pass

    def destroy(self) -> None:
        try:
            self.win.destroy()
        except Exception:
            pass


class ChiefApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.ui: queue.Queue = queue.Queue()
        self.busy = False
        self._voice_recording = False
        self._voice_stop_ev = threading.Event()
        self._last_esc = 0.0
        self._last_error = ""
        self._active_tab = "command"
        self._art_image: Image.Image | None = None
        self._photo: ImageTk.PhotoImage | None = None

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.consent = ShareConsentStore()
        self.history = HistoryStore()
        self.notes = AppNotesStore()
        self.logger = RotatingLog()
        self.engine = ChiefEngine(history=self.history, notes=self.notes, logger=self.logger)

        default_model = select_best_model()
        self.mode_var = tk.StringVar(value="drive")
        self.model_var = tk.StringVar(value=default_model)
        self.decider_var = tk.StringVar(value="local")
        self.voice_var = tk.StringVar(value="Indian Male (Prabhat)")
        self.mask_pw_var = tk.BooleanVar(value=True)
        self.private_app_var = tk.StringVar(value="")

        root.title(f"Chief v{CHIEF_VERSION} — Unified AI Companion")
        root.configure(bg=BG_ROOT)
        root.geometry("980x700+28+24")
        root.minsize(840, 580)
        root.bind("<Escape>", self._on_escape)

        # ---- 1. Header ----
        header = tk.Frame(root, bg=BG_SURFACE, padx=14, pady=10, highlightbackground=BORDER, highlightthickness=1)
        header.pack(fill="x", padx=12, pady=(10, 6))

        top_row = tk.Frame(header, bg=BG_SURFACE)
        top_row.pack(fill="x")
        tk.Label(top_row, text="● C·H·I·E·F", bg=BG_SURFACE, fg=ACCENT_SKY, font=("Cascadia Mono", 12, "bold")).pack(side="left")
        self.status_var = tk.StringVar(value="Ready · Ctrl+Shift+Space summon · Ctrl+Alt+Space voice · 2×Esc stop")
        tk.Label(top_row, textvariable=self.status_var, bg=BG_SURFACE, fg=FG_MUTED, font=("Segoe UI", 9), padx=10).pack(side="left")

        _pill_button(top_row, "■ Stop (2×Esc)", lambda: self.emergency_stop(pause_wake=False), bg="#991B1B", hover=ACCENT_RED, padx=10, pady=4).pack(side="right")
        _pill_button(top_row, "✨ Explain Screen", self.explain_now, bg="#B45309", hover="#D97706", padx=11, pady=4).pack(side="right", padx=(0, 8))

        drop_row = tk.Frame(header, bg=BG_SURFACE)
        drop_row.pack(fill="x", pady=(8, 0))
        ModernDropdown(drop_row, label="Mode", variable=self.mode_var, values=list(MODES), width_chars=9, accent=ACCENT_GOLD).pack(side="left", padx=(0, 8))
        ModernDropdown(drop_row, label="Model", variable=self.model_var, values=list(PROVIDER_MODELS), width_chars=23, accent=ACCENT_SKY).pack(side="left", padx=(0, 8))
        ModernDropdown(drop_row, label="Decider", variable=self.decider_var, values=list(DECIDER_CATALOG), width_chars=14, accent="#A78BFA").pack(side="left")

        # ---- 2. Voice Bar (Natural Indian Neural Voice + Live Mic Meter) ----
        vbar = tk.Frame(root, bg=BG_CARD, padx=12, pady=6, highlightbackground=BORDER, highlightthickness=1)
        vbar.pack(fill="x", padx=12, pady=(0, 6))

        self.tts = ChiefTTS(enabled=True, voice=self.voice_var.get())
        self.wake = WakeListener(
            self.tts,
            on_wake=lambda m: self.ui.put(("wake", m)),
            on_command=lambda c: self.ui.put(("voice_cmd", c)),
            on_stop=lambda: self.ui.put(("voice_stop", None)),
            on_status=lambda s: self.ui.put(("vstatus", s)),
            on_heard=lambda t: self.ui.put(("vstatus", f'Heard: "{t[:52]}"')),
            on_level=lambda r: self.ui.put(("vlevel", r)),
            on_error=lambda e: self.ui.put(("verr", e)),
            direct_commands=True,
        )

        self.wake_btn = _pill_button(vbar, "🎙 Voice: Always ON", self.toggle_wake, bg=ACCENT_GREEN, hover="#16A34A", padx=10, pady=4)
        self.wake_btn.pack(side="left", padx=(0, 6))
        self.speak_btn = _pill_button(vbar, "🔊 Speak: ON", self.toggle_speak, bg="#1D4ED8", hover=ACCENT_BLUE, padx=10, pady=4)
        self.speak_btn.pack(side="left", padx=(0, 8))
        ModernDropdown(vbar, label="Voice", variable=self.voice_var, values=list(INDIAN_VOICES.keys()), width_chars=18, accent=ACCENT_GOLD, on_change=self._on_voice_change).pack(side="left", padx=(0, 10))

        self.mic_dot = tk.Canvas(vbar, width=12, height=12, bg=BG_CARD, highlightthickness=0)
        self.mic_dot.pack(side="left", padx=(0, 6))
        self._dot_id = self.mic_dot.create_oval(1, 1, 11, 11, fill="#22C55E", outline="")
        self.meter = tk.Canvas(vbar, width=76, height=20, bg=BG_ROOT, highlightthickness=0)
        self.meter.pack(side="left", padx=(0, 10))
        self._bars = [self.meter.create_rectangle(i * 6 + 2, 9, i * 6 + 6, 11, fill=ACCENT_SKY, outline="") for i in range(12)]
        self.vstatus_var = tk.StringVar(value='Listening directly (say "open whatsapp", "Hey Chief", etc.)')
        tk.Label(vbar, textvariable=self.vstatus_var, bg=BG_CARD, fg=FG_PRIMARY, font=("Segoe UI", 9)).pack(side="left", fill="x", expand=True)

        # ---- 3. Segmented 4-Tab Bar ----
        tbar = tk.Frame(root, bg=BG_ROOT)
        tbar.pack(fill="x", padx=12, pady=(0, 6))
        self._tbtns: dict[str, tk.Button] = {}
        self._tframes: dict[str, tk.Frame] = {}
        for k, lbl in (("command", "💬 Command & Screen"), ("studio", "🎨 Art Studio"), ("history", "🕘 History"), ("settings", "⚙ Privacy & Notes")):
            b = tk.Button(tbar, text=lbl, command=lambda key=k: self.switch_tab(key), bg=BG_PILL, fg=FG_MUTED, activebackground=BG_PILL_HOVER, activeforeground="#FFFFFF", relief="flat", bd=0, padx=14, pady=7, cursor="hand2", font=("Segoe UI", 10, "bold"))
            b.pack(side="left", padx=(0, 6))
            self._tbtns[k] = b

        self.content = tk.Frame(root, bg=BG_SURFACE, highlightbackground=BORDER, highlightthickness=1)
        self.content.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self._build_command_tab()
        self._build_studio_tab()
        self._build_history_tab()
        self._build_settings_tab()
        self.switch_tab("command")

        # ---- 4. Bottom Command Bar ----
        bar = tk.Frame(root, bg=BG_ROOT)
        bar.pack(fill="x", padx=12, pady=(0, 12))
        ew = tk.Frame(bar, bg=BG_CARD, highlightbackground=BORDER, highlightthickness=1)
        ew.pack(side="left", fill="x", expand=True)
        self.entry = tk.Entry(ew, font=("Segoe UI", 11), bg=BG_CARD, fg=FG_PRIMARY, insertbackground=ACCENT_SKY, relief="flat", bd=8)
        self.entry.pack(fill="x", expand=True)
        self.entry.bind("<Return>", lambda _e: self.go())

        _pill_button(bar, "Run →", self.go, bg=ACCENT_BLUE, hover="#3B82F6", padx=16, pady=9, font_size=10).pack(side="left", padx=(8, 0))
        self.voice_btn = _pill_button(bar, "🎤 Voice", self.voice_toggle, bg=ACCENT_TEAL, hover="#14B8A6", padx=13, pady=9, font_size=10)
        self.voice_btn.pack(side="left", padx=(6, 0))
        _pill_button(bar, "✨ Explain", self.explain_now, bg="#B45309", hover="#D97706", padx=12, pady=9, font_size=10).pack(side="left", padx=(6, 0))

        # Background Stop Bar + Global Hotkeys
        self.bg_stop = BackgroundStopBar(
            root,
            on_stop=lambda: self.emergency_stop(pause_wake=True),
            on_toggle_mic=self.toggle_wake,
            on_show=self._restore,
        )
        root.bind("<Unmap>", self._on_unmap)
        root.bind("<Map>", self._on_map)

        self.hotkeys = GlobalHotkeyManager(
            on_summon=lambda: self.ui.put(("summon", None)),
            on_ptt=lambda: self.ui.put(("ptt", None)),
        )
        try:
            self.hotkeys.start()
        except Exception:
            pass

        root.protocol("WM_DELETE_WINDOW", self._on_close)
        _exclude_hwnd(root)
        self.logger.write(f"Chief v{CHIEF_VERSION} started (mode={self.mode_var.get()}, model={default_model})")
        self.say(
            "Chief: Systems online! Try chained voice or typed commands like "
            "'open notepad and write hello world and open paint and draw a 3D cube', "
            "'open youtube and play a song', or click '✨ Explain Screen'."
        )
        prewarm_connections()
        prewarm_stt()
        self.tts.prewarm_common()
        self.wake.start()
        self.tick()

    # ---- Tabs ----
    def _build_command_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_SURFACE, padx=12, pady=10)
        self._tframes["command"] = f
        chips = tk.Frame(f, bg=BG_SURFACE)
        chips.pack(fill="x", pady=(0, 8))
        for lbl, cmd in (
            ("✨ Explain Screen", self.explain_now),
            ("🧊 3D Paint", lambda: self.go("open paint 3d and draw a 3d cube")),
            ("⭕ Circle (Paint)", lambda: self.go("draw a circle in paint")),
            ("🌸 Anime", lambda: self.go("create anime hero standing under cherry blossoms at sunset")),
            ("🎬 Adobe", lambda: self.go("open adobe express")),
            ("💬 WhatsApp", lambda: self.go("open whatsapp")),
            ("🎵 Song", lambda: self.go("open youtube and play a telugu song")),
        ):
            _pill_button(chips, lbl, cmd, bg=BG_PILL, padx=9, pady=4, font_size=9).pack(side="left", padx=(0, 5))

        self.card = tk.Frame(f, bg=BG_CARD, padx=10, pady=8, highlightbackground=ACCENT_SKY, highlightthickness=1)
        chead = tk.Frame(self.card, bg=BG_CARD)
        chead.pack(fill="x", pady=(0, 4))
        self.card_title = tk.Label(chead, text="✨ Chief Answer", bg=BG_CARD, fg=ACCENT_SKY, font=("Segoe UI", 10, "bold"))
        self.card_title.pack(side="left")
        _pill_button(chead, "Dismiss", self._hide_card, bg=BG_PILL, padx=8, pady=2, font_size=8).pack(side="right")
        _pill_button(chead, "Copy", self._copy_card, bg=ACCENT_BLUE, padx=8, pady=2, font_size=8).pack(side="right", padx=(0, 6))
        self.card_txt = scrolledtext.ScrolledText(self.card, height=5, bg=BG_ROOT, fg=FG_PRIMARY, font=("Segoe UI", 10), wrap="word", bd=0, padx=8, pady=6)
        self.card_txt.pack(fill="x")
        self._card_raw = ""

        self.log = scrolledtext.ScrolledText(f, bg=BG_ROOT, fg="#E2E8F0", font=("Segoe UI", 10), wrap="word", bd=0, padx=10, pady=8)
        self.log.pack(fill="both", expand=True)

    def _build_studio_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_SURFACE, padx=12, pady=10)
        self._tframes["studio"] = f
        bar = tk.Frame(f, bg=BG_SURFACE)
        bar.pack(fill="x", pady=(0, 8))
        self.studio_var = tk.StringVar(value="Art Studio — High-res cel-shaded anime & 3D renders appear here.")
        tk.Label(bar, textvariable=self.studio_var, bg=BG_SURFACE, fg=FG_MUTED, font=("Segoe UI", 9)).pack(side="left")
        _pill_button(bar, "💾 Save PNG", self._save_art, bg=BG_PILL, padx=9, pady=4, font_size=9).pack(side="right")
        _pill_button(bar, "🎬 Open in Adobe", self._open_art_adobe, bg="#7C3AED", hover="#8B5CF6", padx=9, pady=4, font_size=9).pack(side="right", padx=(0, 6))
        _pill_button(bar, "🧊 Paint 3D", self._paste_art_3d, bg=ACCENT_BLUE, hover="#3B82F6", padx=9, pady=4, font_size=9).pack(side="right", padx=(0, 6))
        _pill_button(bar, "🖌 Paint", self._paste_art, bg=ACCENT_TEAL, hover="#14B8A6", padx=9, pady=4, font_size=9).pack(side="right", padx=(0, 6))
        _pill_button(bar, "✨ Improve", lambda: self.go("make it more accurate"), bg="#B45309", hover="#D97706", padx=9, pady=4, font_size=9).pack(side="right", padx=(0, 6))
        self.canvas = tk.Canvas(f, bg="#0B1120", highlightthickness=1, highlightbackground=BORDER)
        self.canvas.pack(fill="both", expand=True)

    def _build_history_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_SURFACE, padx=12, pady=10)
        self._tframes["history"] = f
        top = tk.Frame(f, bg=BG_SURFACE)
        top.pack(fill="x", pady=(0, 8))
        tk.Label(top, text="Search:", bg=BG_SURFACE, fg=FG_MUTED, font=("Segoe UI", 9)).pack(side="left")
        self._hsearch = tk.StringVar()
        tk.Entry(top, textvariable=self._hsearch, bg=BG_CARD, fg=FG_PRIMARY, relief="flat", bd=5).pack(side="left", fill="x", expand=True, padx=8)
        _pill_button(top, "Replay (Dry-run)", self._replay_sel, bg=ACCENT_BLUE, padx=10, pady=4, font_size=9).pack(side="right")
        _pill_button(top, "Copy Log", self._copy_hist, bg=BG_PILL, padx=10, pady=4, font_size=9).pack(side="right", padx=(0, 6))

        body = tk.Frame(f, bg=BG_SURFACE)
        body.pack(fill="both", expand=True)
        self._hlist = tk.Listbox(body, bg=BG_ROOT, fg=FG_PRIMARY, selectbackground=ACCENT_BLUE, bd=0, highlightthickness=1, highlightbackground=BORDER, width=38, font=("Segoe UI", 9))
        self._hlist.pack(side="left", fill="y", padx=(0, 8))
        self._hdetail = scrolledtext.ScrolledText(body, bg=BG_ROOT, fg="#CBD5E1", font=("Consolas", 9), wrap="word", bd=0, padx=8, pady=6)
        self._hdetail.pack(side="left", fill="both", expand=True)
        self._hitems: list[TaskRecord] = []
        self._hsel: TaskRecord | None = None
        self._hlist.bind("<<ListboxSelect>>", self._on_hsel)
        self._hsearch.trace_add("write", lambda *_: self._refresh_hist())

    def _build_settings_tab(self) -> None:
        f = tk.Frame(self.content, bg=BG_SURFACE, padx=12, pady=10)
        self._tframes["settings"] = f
        priv = tk.Frame(f, bg=BG_CARD, padx=12, pady=10, highlightbackground=BORDER, highlightthickness=1)
        priv.pack(fill="x", pady=(0, 10))
        tk.Label(priv, text="Privacy & Safety Shield", bg=BG_CARD, fg=ACCENT_SKY, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 6))
        r1 = tk.Frame(priv, bg=BG_CARD)
        r1.pack(fill="x")
        tk.Checkbutton(r1, text="Mask Password Managers", variable=self.mask_pw_var, bg=BG_CARD, fg=FG_PRIMARY, selectcolor=BG_ROOT, activebackground=BG_CARD, font=("Segoe UI", 9)).pack(side="left", padx=(0, 14))
        tk.Label(r1, text="Private One-App Filter:", bg=BG_CARD, fg=FG_MUTED, font=("Segoe UI", 9)).pack(side="left")
        tk.Entry(r1, textvariable=self.private_app_var, width=20, bg=BG_ROOT, fg=FG_PRIMARY, relief="flat", bd=4).pack(side="left", padx=6)
        _pill_button(priv, "📋 Copy Redacted Diagnostic Report", self._copy_diag, bg=BG_PILL, padx=10, pady=5, font_size=9).pack(anchor="w", pady=(8, 0))

        nbox = tk.Frame(f, bg=BG_CARD, padx=12, pady=10, highlightbackground=BORDER, highlightthickness=1)
        nbox.pack(fill="both", expand=True)
        tk.Label(nbox, text="Per-App Notes (injected only when matching app is active)", bg=BG_CARD, fg=ACCENT_GOLD, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 6))
        form = tk.Frame(nbox, bg=BG_CARD)
        form.pack(fill="x", pady=(0, 6))
        self._napp, self._ntxt = tk.StringVar(), tk.StringVar()
        tk.Label(form, text="App:", bg=BG_CARD, fg=FG_MUTED, font=("Segoe UI", 9)).pack(side="left")
        tk.Entry(form, textvariable=self._napp, width=14, bg=BG_ROOT, fg=FG_PRIMARY, relief="flat", bd=4).pack(side="left", padx=6)
        tk.Label(form, text="Note:", bg=BG_CARD, fg=FG_MUTED, font=("Segoe UI", 9)).pack(side="left")
        tk.Entry(form, textvariable=self._ntxt, bg=BG_ROOT, fg=FG_PRIMARY, relief="flat", bd=4).pack(side="left", fill="x", expand=True, padx=6)
        _pill_button(form, "Add", self._add_note, bg=ACCENT_BLUE, padx=10, pady=4, font_size=9).pack(side="left")
        _pill_button(form, "Remove App", self._del_note, bg=BG_PILL, padx=10, pady=4, font_size=9).pack(side="left", padx=(6, 0))
        self._ndisp = scrolledtext.ScrolledText(nbox, height=8, bg=BG_ROOT, fg="#E2E8F0", font=("Consolas", 9), bd=0, padx=8, pady=6)
        self._ndisp.pack(fill="both", expand=True)

    def switch_tab(self, key: str) -> None:
        self._active_tab = key
        for k, fr in self._tframes.items():
            fr.pack_forget()
        self._tframes[key].pack(fill="both", expand=True)
        for k, b in self._tbtns.items():
            b.configure(bg=ACCENT_BLUE if k == key else BG_PILL, fg="#FFFFFF" if k == key else FG_MUTED)
        if key == "history":
            self._refresh_hist()
        elif key == "settings":
            self._refresh_notes()
        elif key == "studio":
            self._draw_art()

    # ---- Actions ----
    def say(self, text: str) -> None:
        self.log.insert("end", redact_secrets(text) + "\n")
        self.log.see("end")

    def _show_card(self, text: str, is_error: bool = False) -> None:
        self._card_raw = redact_secrets(text)
        self.card_title.config(text="⚠ Error" if is_error else "✨ Chief Answer", fg="#FCA5A5" if is_error else ACCENT_SKY)
        self.card_txt.configure(state="normal")
        self.card_txt.delete("1.0", "end")
        self.card_txt.insert("1.0", self._card_raw)
        self.card_txt.configure(state="disabled")
        self.card.pack(fill="x", pady=(0, 8), before=self.log)

    def _hide_card(self) -> None:
        self.card.pack_forget()

    def _copy_card(self) -> None:
        if self._card_raw:
            pyperclip.copy(self._card_raw)
            self.say("Copied to clipboard.")

    def _draw_art(self) -> None:
        if self._art_image is None:
            return
        cw, ch = max(240, self.canvas.winfo_width()), max(240, self.canvas.winfo_height())
        im = self._art_image.copy()
        im.thumbnail((cw - 14, ch - 14), Image.Resampling.LANCZOS)
        self._photo = ImageTk.PhotoImage(im)
        self.canvas.delete("all")
        self.canvas.create_image(cw // 2, ch // 2, image=self._photo)

    def _save_art(self) -> None:
        if self._art_image is None:
            return
        p = filedialog.asksaveasfilename(defaultextension=".png", filetypes=[("PNG", "*.png")])
        if p:
            self._art_image.save(p)
            self.say(f"Saved artwork to {p}")

    def _paste_art(self) -> None:
        if self._art_image is None:
            self.say("Generate artwork in Art Studio first.")
            return
        img = self._art_image
        self.root.iconify()
        self.bg_stop.show("Pasting to Paint...", color=ACCENT_SKY, mic_on=self.wake.is_running)

        def _w():
            ok, msg = paste_image_into_paint(img)
            self.ui.put(("log", f"Chief: {msg}"))
            self.ui.put(("done", (msg if ok else "", "" if ok else msg)))

        threading.Thread(target=_w, daemon=True).start()

    def _paste_art_3d(self) -> None:
        if self._art_image is None:
            self.say("Generate artwork in Art Studio first.")
            return
        img = self._art_image
        self.root.iconify()
        self.bg_stop.show("Sending to Paint 3D...", color=ACCENT_SKY, mic_on=self.wake.is_running)

        def _w():
            ok, msg = paste_image_into_paint3d(img)
            self.ui.put(("log", f"Chief: {msg}"))
            self.ui.put(("done", (msg if ok else "", "" if ok else msg)))

        threading.Thread(target=_w, daemon=True).start()

    def _open_art_adobe(self) -> None:
        img = self._art_image
        prompt = self.engine.last_art_prompt or ""
        self.root.iconify()
        self.bg_stop.show("Opening Adobe...", color=ACCENT_SKY, mic_on=self.wake.is_running)

        def _w():
            ok, msg = open_in_adobe(img, prompt=prompt)
            self.ui.put(("log", f"Chief: {msg}"))
            self.ui.put(("done", (msg if ok else "", "" if ok else msg)))

        threading.Thread(target=_w, daemon=True).start()

    def _on_voice_change(self, label: str) -> None:
        vid = self.tts.set_voice(label)
        self.say(f"Voice switched to {label} ({vid}).")
        if self.tts.enabled:
            self.tts.speak("Hello! I am Chief, ready to help you.")

    def toggle_wake(self) -> None:
        # Cycle 3 clear modes: Always Listen (direct) -> "Hey Chief" wake only -> OFF
        if self.wake.is_running and self.wake.direct_commands:
            self.wake.direct_commands = False
            self.wake_btn.config(text='🎙 "Hey Chief" Only', bg="#1D4ED8")
            self.vstatus_var.set('Listening for "Hey Chief"...')
            self.mic_dot.itemconfig(self._dot_id, fill=ACCENT_SKY)
            if self.root.state() == "iconic":
                self.bg_stop.show('Chief · "Hey Chief"', color=ACCENT_SKY, mic_on=True)
        elif self.wake.is_running:
            self.wake.stop()
            self.tts.stop()
            self.wake_btn.config(text="🎙 Voice: OFF", bg=BG_PILL)
            self.mic_dot.itemconfig(self._dot_id, fill="#64748B")
            if self.root.state() == "iconic":
                self.bg_stop.show("Chief · Mic Muted", color="#64748B", mic_on=False)
        else:
            self.wake.direct_commands = True
            self.wake.start()
            self.wake_btn.config(text="🎙 Voice: Always ON", bg=ACCENT_GREEN)
            self.vstatus_var.set('Listening directly (say "open whatsapp", "Hey Chief", etc.)')
            self.mic_dot.itemconfig(self._dot_id, fill="#22C55E")
            if self.root.state() == "iconic":
                self.bg_stop.show("Chief · Listening", color="#22C55E", mic_on=True)

    def toggle_speak(self) -> None:
        self.tts.enabled = not self.tts.enabled
        if not self.tts.enabled:
            self.tts.stop()
            self.speak_btn.config(text="🔊 Speak: OFF", bg=BG_PILL)
        else:
            self.speak_btn.config(text="🔊 Speak: ON", bg="#1D4ED8")

    def voice_toggle(self) -> None:
        if self.busy:
            return
        if self._voice_recording:
            self._voice_stop_ev.set()
            self.vstatus_var.set("Transcribing...")
            return
        self._voice_recording = True
        self._voice_stop_ev.clear()
        self.voice_btn.config(text="⏹ Stop & Send", bg=ACCENT_RED)
        self.say("Listening... speak your command(s), then pause or click '⏹ Stop & Send'.")

        def _cap():
            try:
                txt = self.wake.listen_once(timeout_sec=9.0, manual_stop_event=self._voice_stop_ev)
                if txt:
                    self.ui.put(("voice_cmd", txt))
                else:
                    self.ui.put(("log", f"Did not catch speech (peak RMS={self.wake.last_peak_rms:.1f}). Try speaking clearly."))
            except Exception as exc:
                self.ui.put(("verr", str(exc)))
            finally:
                self.ui.put(("vdone", None))

        threading.Thread(target=_cap, daemon=True).start()

    def explain_now(self) -> None:
        self.switch_tab("command")
        self.go("explain the content on my screen")

    def emergency_stop(self, pause_wake: bool = False) -> None:
        n = self.engine.stop()
        self.tts.stop()
        if pause_wake and self.wake.is_running:
            self.wake.stop()
            self.wake_btn.config(text="🎙 Voice: OFF", bg=BG_PILL)
            self.mic_dot.itemconfig(self._dot_id, fill="#64748B")
        msg = f"Stopped ({n} inputs released" + (", background mic paused)." if pause_wake else ").")
        self.say(msg)
        if self.root.state() == "iconic":
            self.bg_stop.show("Chief · Stopped", color=ACCENT_RED, mic_on=self.wake.is_running)

    def _ensure_consent(self) -> bool:
        v, m = normalize_spec(self.model_var.get())
        if v in ("fake", "ollama", "lmstudio", "vllm", "chatgpt"):
            return True
        recips = [f"{v}:{m}"]
        if self.consent.is_accepted(recips):
            return True
        ok = messagebox.askokcancel(
            "Share Consent — Chief",
            f"Allow Chief to send screen images & prompts to {recips[0]}?\n\nPassword managers are masked black automatically.",
            parent=self.root,
        )
        if ok:
            self.consent.accept(recips)
        return bool(ok)

    def _command_needs_cloud(self, text: str) -> bool:
        for sub in split_commands(text):
            r = route_step(sub, resolve_yt_autoplay=False)
            if r.kind in ("explain", "planner", "art", "anime", "refine"):
                return True
            if r.kind == "paint" and r.paint is not None and not r.paint.is_geometry:
                return True
        return False

    def go(self, task_override: str | None = None, mode_override: str | None = None) -> None:
        text = (task_override if task_override is not None else self.entry.get()).strip()
        if not text or self.busy:
            return
        if self._command_needs_cloud(text) and not self._ensure_consent():
            return
        mode = mode_override or self.mode_var.get()
        model = self.model_var.get()
        mask_pw = bool(self.mask_pw_var.get())
        priv_app = self.private_app_var.get().strip()

        if task_override is None:
            self.entry.delete(0, "end")
        self.busy = True
        self.wake.ignore_while_acting = True
        self.status_var.set(f"Running ({mode}): {text[:46]}...")
        self.say(f"You ({mode}): {text}")

        low = text.lower()
        is_art_only = low.startswith(("draw ", "create ", "generate ", "make ", "render ")) and "paint" not in low and "and " not in low
        if not is_art_only:
            self.root.iconify()
            self.bg_stop.show(f"Acting: {text[:18]}", color=ACCENT_SKY, mic_on=self.wake.is_running)

        def _worker():
            res = self.engine.execute(
                text,
                mode=mode,
                provider=model,
                mask_passwords=mask_pw,
                private_app=priv_app,
                on_log=lambda m: self.ui.put(("log", f"Chief: {m}")),
                on_art=lambda im, note: self.ui.put(("art", (im, note))),
            )
            self.ui.put(("done", (res.answer, res.error)))

        threading.Thread(target=_worker, daemon=True).start()

    # ---- History / Notes / Window Lifecycle ----
    def _refresh_hist(self) -> None:
        self._hlist.delete(0, "end")
        self._hitems = self.history.tasks(self._hsearch.get())
        for t in self._hitems:
            self._hlist.insert("end", f"[{t.mode}] {t.title[:44]}")

    def _on_hsel(self, _e=None) -> None:
        sel = self._hlist.curselection()
        if not sel:
            return
        self._hsel = self._hitems[sel[0]]
        self._hdetail.delete("1.0", "end")
        self._hdetail.insert("1.0", self.history.format_task_log(self._hsel))

    def _replay_sel(self) -> None:
        if self._hsel:
            self.switch_tab("command")
            self.go(self._hsel.title, mode_override="dry-run")

    def _copy_hist(self) -> None:
        if self._hsel:
            pyperclip.copy(self.history.format_task_log(self._hsel))
            self.say("Copied task log.")

    def _refresh_notes(self) -> None:
        self._ndisp.delete("1.0", "end")
        all_n = self.notes.all_notes()
        if not all_n:
            self._ndisp.insert("1.0", "(No per-app notes yet.)")
            return
        for app, lines in all_n.items():
            self._ndisp.insert("end", f"[{app}]\n" + "".join(f"  • {l}\n" for l in lines))

    def _add_note(self) -> None:
        try:
            self.notes.add_note(self._napp.get(), self._ntxt.get())
            self._ntxt.set("")
            self._refresh_notes()
        except Exception as exc:
            messagebox.showerror("Per-App Notes", str(exc), parent=self.root)

    def _del_note(self) -> None:
        self.notes.remove_app(self._napp.get())
        self._refresh_notes()

    def _copy_diag(self) -> None:
        rep = build_diagnostic_report(version=CHIEF_VERSION, mode=self.mode_var.get(), model=self.model_var.get(), last_error=self._last_error, log_tail=self.logger.tail())
        pyperclip.copy(rep)
        self.say("Diagnostic report copied to clipboard (all secrets redacted).")

    def _restore(self) -> None:
        self.bg_stop.hide()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.entry.focus_set()

    def _on_unmap(self, evt=None) -> None:
        if evt is not None and evt.widget is not self.root:
            return
        if self.root.state() == "iconic":
            lbl = "Chief · Acting..." if self.busy else ("Chief · Listening" if self.wake.is_running else "Chief · Paused")
            col = ACCENT_SKY if self.busy else ("#22C55E" if self.wake.is_running else "#64748B")
            self.bg_stop.show(lbl, color=col, mic_on=self.wake.is_running)

    def _on_map(self, evt=None) -> None:
        if evt is not None and evt.widget is not self.root:
            return
        if self.root.state() == "normal":
            self.bg_stop.hide()

    def _on_escape(self, _e=None) -> None:
        now = time.monotonic()
        if now - self._last_esc <= 1.0:
            self._last_esc = 0.0
            self.emergency_stop(pause_wake=False)
        else:
            self._last_esc = now

    def _on_close(self) -> None:
        try:
            self.hotkeys.stop()
            self.wake.stop()
            self.tts.stop()
            self.bg_stop.destroy()
        finally:
            self.root.destroy()

    def tick(self) -> None:
        while not self.ui.empty():
            k, data = self.ui.get()
            if k == "log":
                self.say(str(data))
            elif k == "art":
                im, note = data
                self._art_image = im
                self.studio_var.set(str(note))
                self.switch_tab("studio")
                self._draw_art()
            elif k == "vstatus":
                self.vstatus_var.set(str(data))
            elif k == "vlevel":
                rms = float(data)
                norm = min(1.0, max(0.0, rms / 160.0))
                col = ACCENT_GOLD if rms >= 45.0 else ACCENT_SKY
                weights = (0.35, 0.55, 0.8, 1.0, 0.9, 0.7, 0.95, 1.0, 0.75, 0.5, 0.4, 0.3)
                for i, bid in enumerate(self._bars):
                    h = max(2, int(18 * norm * weights[i]))
                    self.meter.coords(bid, i * 6 + 2, 10 - h // 2, i * 6 + 6, 10 + h // 2)
                    self.meter.itemconfig(bid, fill=col)
            elif k == "vdone":
                self._voice_recording = False
                self.voice_btn.config(text="🎤 Voice", bg=ACCENT_TEAL)
            elif k == "verr":
                self._voice_recording = False
                self.voice_btn.config(text="🎤 Voice", bg=ACCENT_TEAL)
                self.wake_btn.config(text="🎙 Voice: OFF", bg=BG_PILL)
                self.say(f"Voice error: {redact_secrets(str(data))}")
            elif k == "wake":
                self._restore()
                self.say(f"Chief: {data}")
            elif k == "voice_cmd":
                self.say(f"Voice: {data}")
                self.go(str(data))
            elif k == "voice_stop":
                self.emergency_stop(pause_wake=False)
            elif k == "summon":
                if self.root.state() == "iconic" or not self.root.winfo_viewable():
                    self._restore()
                else:
                    self.root.iconify()
            elif k == "ptt":
                self._restore()
                self.voice_toggle()
            elif k == "done":
                ans, err = data
                self.busy = False
                self.wake.ignore_while_acting = False
                self.status_var.set("Ready · Ctrl+Shift+Space summon · Ctrl+Alt+Space voice · 2×Esc stop")
                self._restore()
                if err:
                    self._last_error = str(err)
                    self._show_card(str(err), is_error=True)
                elif ans:
                    self._show_card(str(ans), is_error=False)
                    if self.tts.enabled:
                        first_line = str(ans).strip().splitlines()[0][:180]
                        self.tts.speak(first_line)
        self.root.after(60, self.tick)


def _focus_existing() -> bool:
    if os.name != "nt":
        return False
    u = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def _cb(h, _l):
        n = u.GetWindowTextLengthW(h)
        if n > 0:
            b = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, b, n + 1)
            if "Unified AI Companion" in b.value and b.value.startswith("Chief "):
                found.append(int(h))
                return False
        return True

    try:
        u.EnumWindows(_cb, 0)
        if found:
            u.ShowWindow(found[0], 9)
            u.ShowWindow(found[0], 5)
            u.SetForegroundWindow(found[0])
            return True
    except Exception:
        pass
    return False


def launch_gui() -> int:
    if _focus_existing():
        return 0
    if os.name == "nt":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
    try:
        root = tk.Tk()
        ChiefApp(root)
        root.update_idletasks()
        root.deiconify()
        root.lift()
        root.attributes("-topmost", True)
        if os.name == "nt":
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
            ctypes.windll.user32.ShowWindow(hwnd, 1)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        root.after(300, lambda: root.attributes("-topmost", False))
        root.mainloop()
        return 0
    except Exception as exc:
        import traceback

        DATA_DIR.mkdir(parents=True, exist_ok=True)
        elog = DATA_DIR / "logs" / "startup_error.log"
        elog.parent.mkdir(parents=True, exist_ok=True)
        elog.write_text(traceback.format_exc(), encoding="utf-8")
        if os.name == "nt":
            ctypes.windll.user32.MessageBoxW(0, f"Chief failed to start:\n{exc}\n\nLog: {elog}", "Chief Startup Error", 0x10)
        raise
