"""Executor safety guards, instant-command router, mic stall watchdog, and Answer Card state."""

from __future__ import annotations

import re
import shlex
import urllib.request
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import quote, quote_plus

from freefall import instant

POSITIONAL_SCREEN_RE = re.compile(
    r"\b(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|last|next|previous|"
    r"this|that|here|on\s+screen|top|bottom|left|right|center|middle|corner|"
    r"position|row|column|link|thumbnail|card)\b",
    re.I,
)

_TYPO_FIXES: tuple[tuple[str, str], ...] = (
    (r"\byou\s+tube\b", "youtube"),
    (r"\b(?:youtbe|yutube|utube|youtub)\b", "youtube"),
    (r"\b(?:musuc|musik|muisc)\b", "music"),
    (r"\b(?:spotfy|spotifi|spotiify)\b", "spotify"),
    (r"\b(?:gogle|gooogle|goole)\b", "google"),
    (r"\b(?:gmial|gmal|gamil)\b", "gmail"),
    (r"\b(?:crome|chome)\b", "chrome"),
)

_KNOWN_SITES: dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "youtube music": "https://music.youtube.com",
    "yt music": "https://music.youtube.com",
    "spotify": "https://open.spotify.com",
    "gmail": "https://mail.google.com",
    "google": "https://www.google.com",
}

_ZERO_MODEL_KEYS: dict[str, list[str]] = {
    "next tab": ["ctrl", "tab"],
    "prev tab": ["ctrl", "shift", "tab"],
    "new tab": ["ctrl", "t"],
    "open new tab": ["ctrl", "t"],
    "close tab": ["ctrl", "w"],
    "close this tab": ["ctrl", "w"],
    "previous tab": ["ctrl", "shift", "tab"],
    "reopen tab": ["ctrl", "shift", "t"],
    "go back": ["alt", "left"],
    "go forward": ["alt", "right"],
    "refresh": ["f5"],
    "reload": ["f5"],
    "copy": ["ctrl", "c"],
    "paste": ["ctrl", "v"],
    "save": ["ctrl", "s"],
    "select all": ["ctrl", "a"],
    "full screen": ["f11"],
    "fullscreen": ["f11"],
    "mute": ["volumemute"],
    "unmute": ["volumemute"],
    "volume up": ["volumeup"],
    "volume down": ["volumedown"],
    "pause music": ["playpause"],
    "next song": ["nexttrack"],
    "skip song": ["nexttrack"],
    "previous song": ["prevtrack"],
    "switch window": ["alt", "tab"],
    "show desktop": ["win", "d"],
}

_VIDEO_ID_RE = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')
_MULTI_STEP_RE = re.compile(r"\b(?:and|then|after|before)\b|[,;]", re.I)


def has_positional_reference(text: str) -> bool:
    """Return True when text refers to a specific position/item on screen."""
    return bool(POSITIONAL_SCREEN_RE.search(str(text or "")))


def resolve_youtube_watch_url(
    query: str,
    *,
    opener=None,
    timeout_s: float = 2.5,
) -> str:
    """Resolve the first YouTube search result directly to a `watch?v=<id>` autoplay URL.

    Falls back cleanly to the search results URL if offline or timed out.
    """
    q = str(query or "").strip()
    search_url = f"https://www.youtube.com/results?search_query={quote_plus(q)}"
    if not q:
        return "https://music.youtube.com"
    try:
        req = urllib.request.Request(
            search_url,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        )
        open_fn = opener if opener is not None else urllib.request.urlopen
        with open_fn(req, timeout=timeout_s) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        match = _VIDEO_ID_RE.search(html)
        if match:
            return f"https://www.youtube.com/watch?v={match.group(1)}"
    except Exception:
        pass
    return search_url


def _normalize_media_text(text: str) -> str:
    s = " ".join(str(text or "").strip().lower().split())
    s = s.rstrip(".!?")
    for pattern, repl in _TYPO_FIXES:
        s = re.sub(pattern, repl, s, flags=re.I)
    return s


def _route_media_or_web_command(text: str, *, resolve_yt_autoplay: bool = False) -> list[dict] | None:
    """Offline instant router for common media & web commands (zero LLM call).

    CRITICAL: Requests containing positional/on-screen references (e.g.
    "play the first song", "play song at top right", "open first link")
    ALWAYS return None so the visual planner clicks the exact item on screen.
    """
    s = _normalize_media_text(text)
    if not s or _MULTI_STEP_RE.search(s):
        return None

    # Never hijack positional/deictic on-screen references into a search URL!
    if has_positional_reference(s):
        if s in _ZERO_MODEL_KEYS:
            return [{"do": "key", "keys": list(_ZERO_MODEL_KEYS[s])}]
        return None

    # High-frequency zero-model keyboard/media/window shortcuts.
    if s in _ZERO_MODEL_KEYS:
        return [{"do": "key", "keys": list(_ZERO_MODEL_KEYS[s])}]

    # Direct known site opens ("open youtube", "open spotify", etc.)
    m_open = re.fullmatch(r"(?:open|launch|go\s+to)\s+(?:the\s+)?(.+?)(?:\s+app|\s+website|\s+site)?", s)
    if m_open:
        site = m_open.group(1).strip()
        if site in _KNOWN_SITES:
            return [{"do": "open", "name": _KNOWN_SITES[site]}]

    # Generic music shortcut ("play music", "play songs", "play some music")
    if re.fullmatch(r"play\s+(?:some\s+)?(?:music|songs?|tracks?)", s):
        return [{"do": "open", "name": "https://music.youtube.com"}]

    # "play music from youtube" / "play songs on youtube" -> YouTube Music
    if re.fullmatch(r"play\s+(?:some\s+)?(?:music|songs?|tracks?)\s+(?:on|from|in)\s+youtube", s):
        return [{"do": "open", "name": "https://music.youtube.com"}]

    # "play <query> (on|from|in) youtube" or "play youtube <query>"
    m_yt = re.fullmatch(r"play\s+(.+?)\s+(?:on|from|in)\s+youtube", s) or re.fullmatch(r"play\s+youtube\s+(.+)", s)
    if m_yt:
        q = m_yt.group(1).strip()
        if q:
            url = (
                resolve_youtube_watch_url(q)
                if resolve_yt_autoplay
                else f"https://www.youtube.com/results?search_query={quote_plus(q)}"
            )
            return [{"do": "open", "name": url}]

    # "play music from spotify" / "play <query> (on|from|in) spotify"
    if re.fullmatch(r"play\s+(?:some\s+)?(?:music|songs?|tracks?)\s+(?:on|from|in)\s+spotify", s):
        return [{"do": "open", "name": "https://open.spotify.com"}]
    m_sp = re.fullmatch(r"play\s+(.+?)\s+(?:on|from|in)\s+spotify", s) or re.fullmatch(r"play\s+spotify\s+(.+)", s)
    if m_sp:
        q = m_sp.group(1).strip()
        if q:
            return [{"do": "open", "name": f"https://open.spotify.com/search/{quote(q)}"}]

    # Short "play <query>" -> YouTube autoplay (or search URL when offline/fast mode)
    m_play = re.fullmatch(r"play\s+(.+)", s)
    if m_play:
        q = m_play.group(1).strip()
        if 1 <= len(q.split()) <= 6:
            url = (
                resolve_youtube_watch_url(q)
                if resolve_yt_autoplay
                else f"https://www.youtube.com/results?search_query={quote_plus(q)}"
            )
            return [{"do": "open", "name": url}]

    # "search [google] for <query>" / "google <query>"
    m_search = re.fullmatch(r"(?:search(?:\s+(?:on\s+)?google)?\s+(?:for\s+)?|google\s+)(.+)", s)
    if m_search:
        q = m_search.group(1).strip()
        if q:
            return [{"do": "open", "name": f"https://www.google.com/search?q={quote_plus(q)}"}]

    return None

MODES: tuple[str, ...] = ("dry-run", "guide", "background", "drive")
POINTER_TOLERANCES: tuple[str, ...] = ("standard", "assistive")

# Normalized sorted tuples of dangerous system/session key chords.
DANGEROUS_CHORDS: frozenset[tuple[str, ...]] = frozenset(
    {
        ("l", "win"),
        ("alt", "ctrl", "del"),
        ("alt", "ctrl", "delete"),
        ("u", "win", "x"),
        ("ctrl", "q", "win"),
        ("alt", "f4", "win"),
    }
)

_KEY_ALIASES = {
    "control": "ctrl",
    "command": "win",
    "cmd": "win",
    "super": "win",
    "windows": "win",
    "meta": "win",
    "option": "alt",
    "escape": "esc",
    "forwarddelete": "delete",
}

_RELEASE_KEYS: tuple[str, ...] = ("ctrl", "shift", "alt", "win")
_RELEASE_BUTTONS: tuple[str, ...] = ("left", "right")


def _norm_key(k: str) -> str:
    low = str(k).strip().lower()
    return _KEY_ALIASES.get(low, low)


def check_key_chord(keys: list[str] | tuple[str, ...]) -> tuple[bool, str]:
    """Refuse dangerous OS/session key chords (lock, log out, Ctrl+Alt+Del)."""
    norm = tuple(sorted({_norm_key(k) for k in (keys or []) if str(k).strip()}))
    if not norm:
        return True, ""
    if norm in DANGEROUS_CHORDS:
        return False, f"Blocked dangerous system key chord: {'+'.join(norm)}"
    # Also block Win+L variants if additional modifier is held (e.g. Win+Shift+L).
    if "win" in norm and "l" in norm and len(norm) <= 3:
        return False, f"Blocked screen-lock key chord: {'+'.join(norm)}"
    return True, ""


def check_modifiers_for_typing(held_modifiers: set[str] | list[str] | tuple[str, ...]) -> tuple[bool, str]:
    """Refuse typing while Ctrl or Alt is held (would trigger unintended shortcuts)."""
    norm = {_norm_key(m) for m in (held_modifiers or [])}
    blocking = sorted(norm & {"ctrl", "alt"})
    if blocking:
        return False, f"Refusing to type while modifier key is held: {', '.join(blocking)}"
    return True, ""


def release_all_inputs(release_fn: Callable[[str, str], None] | None = None) -> list[str]:
    """Release all common held modifier keys and mouse buttons on stop or crash.

    `release_fn(kind, name)` receives `("key", "ctrl")` or `("mouse", "left")`.
    When None, uses pyautogui lazily if installed.
    """
    released: list[str] = []
    if release_fn is None:
        try:
            import pyautogui

            def _default_release(kind: str, name: str) -> None:
                if kind == "key":
                    pyautogui.keyUp(name)
                elif kind == "mouse":
                    pyautogui.mouseUp(button=name)

            release_fn = _default_release
        except Exception:
            return released

    for key in _RELEASE_KEYS:
        try:
            release_fn("key", key)
            released.append(f"key:{key}")
        except Exception:
            continue
    for btn in _RELEASE_BUTTONS:
        try:
            release_fn("mouse", btn)
            released.append(f"mouse:{btn}")
        except Exception:
            continue
    return released


def _translate_freefall_line(line: str, frame_w: int, frame_h: int) -> dict | None:
    """Translate a single `freefall.instant.plan` line into a Chief action dict."""
    parts = shlex.split(line)
    if not parts:
        return None
    verb = parts[0].lower()
    if verb == "scroll" and len(parts) >= 5:
        dy = int(float(parts[4]))
        # Chief's pyautogui.scroll uses positive=up, negative=down (opposite of Freefall pixel dy).
        return {"do": "scroll", "amount": -dy}
    if verb == "press" and len(parts) >= 2:
        keys = [_norm_key(k) for k in parts[1].split("+") if k]
        return {"do": "key", "keys": keys}
    if verb == "type" and len(parts) >= 2:
        return {"do": "type", "text": parts[1]}
    if verb == "open" and len(parts) >= 2:
        return {"do": "open", "name": parts[1]}
    if verb in ("click", "double") and len(parts) >= 3:
        x_px, y_px = float(parts[1]), float(parts[2])
        x_rel = int(round(x_px / max(1, frame_w) * 1000))
        y_rel = int(round(y_px / max(1, frame_h) * 1000))
        if verb == "double":
            return {"do": "double_click", "x": x_rel, "y": y_rel}
        if len(parts) >= 4 and parts[3].lower() == "right":
            return {"do": "right_click", "x": x_rel, "y": y_rel}
        return {"do": "click", "x": x_rel, "y": y_rel}
    return None


def route_instant_command(
    text: str,
    frame_w: int,
    frame_h: int,
    *,
    pointer: tuple[int, int] | None = None,
    last_scroll: tuple[float, int, int] | None = None,
    now: float | None = None,
    app: str | None = None,
    platform_name: str = "windows",
    resolve_yt_autoplay: bool = False,
) -> list[dict] | None:
    """Match an instant command via zero-LLM rules or `freefall.instant`.

    Returns a list of Chief action dicts (which MUST still pass through safety
    checks and the active mode) or None when the request should go to the LLM.
    """
    media_actions = _route_media_or_web_command(text, resolve_yt_autoplay=resolve_yt_autoplay)
    if media_actions is not None:
        return media_actions
    low = " ".join(str(text or "").strip().lower().split())
    if has_positional_reference(low) and (
        low.startswith(("play ", "open ", "click ", "watch "))
    ):
        return None
    intent = instant.match(
        text,
        last_scroll=last_scroll,
        now=now,
        platform=platform_name,
        app=app,
    )
    if intent is None:
        return None
    try:
        lines = instant.plan(intent, width=frame_w, height=frame_h, pointer=pointer)
    except instant.InstantError:
        return None
    actions: list[dict] = []
    for line in lines:
        act = _translate_freefall_line(line, frame_w, frame_h)
        if act is not None:
            actions.append(act)
    return actions or None


class MicrophoneAudioWatch:
    """Audio stall watchdog modeled after Freefall's MicrophoneAudioWatch.

    - Warns after `warn_after_s` (default 2s) with no PCM arriving.
    - Stops capture after `stop_after_s` (default 12s) with no PCM arriving.
    - Auto-recovers to "ok" as soon as PCM resumes.
    """

    def __init__(self, warn_after_s: float = 2.0, stop_after_s: float = 12.0) -> None:
        self.warn_after_s = float(warn_after_s)
        self.stop_after_s = float(stop_after_s)
        self._active = False
        self._last_pcm_at: float | None = None
        self.state = "idle"

    def start(self, now: float) -> None:
        self._active = True
        self._last_pcm_at = float(now)
        self.state = "ok"

    def stop(self) -> None:
        self._active = False
        self._last_pcm_at = None
        self.state = "idle"

    def on_pcm(self, now: float) -> None:
        if not self._active:
            return
        self._last_pcm_at = float(now)
        self.state = "ok"

    def check(self, now: float) -> str:
        if not self._active or self._last_pcm_at is None:
            return "idle"
        gap = float(now) - self._last_pcm_at
        if gap >= self.stop_after_s:
            self.state = "stop"
        elif gap >= self.warn_after_s:
            self.state = "warn"
        else:
            self.state = "ok"
        return self.state


@dataclass
class AnswerCardState:
    """State model for Chief's Answer Card bar."""

    text: str = ""
    is_error: bool = False
    visible: bool = False
    actions: list[str] = field(default_factory=list)

    def show_answer(self, text: str) -> None:
        self.text = str(text or "").strip()
        self.is_error = False
        self.visible = bool(self.text)
        self.actions = ["copy", "insert", "dismiss"] if self.visible else []

    def show_error(self, message: str) -> None:
        msg = str(message or "").strip() or "An unknown error occurred."
        self.text = f"What happened: {msg}"
        self.is_error = True
        self.visible = True
        self.actions = ["copy_report", "dismiss"]

    def dismiss(self) -> None:
        self.text = ""
        self.is_error = False
        self.visible = False
        self.actions = []


class TouchInterruptGuard:
    """Pause Drive mode immediately when physical user pointer movement or key press occurs.

    Respects Pointer Tolerance (`standard` = 28 px, `assistive` = 90 px) so tremors or
    assistive pointer drift do not accidentally trip the pause guard.
    """

    TOLERANCE_PX: dict[str, int] = {"standard": 28, "assistive": 90}

    def __init__(self, tolerance: str = "standard", cursor_fn: Callable[[], tuple[int, int]] | None = None) -> None:
        self.tolerance = tolerance if tolerance in self.TOLERANCE_PX else "standard"
        self._cursor_fn = cursor_fn or self._win32_cursor
        self._expected_pos: tuple[int, int] | None = None
        self.tripped_reason: str = ""

    @staticmethod
    def _win32_cursor() -> tuple[int, int]:
        try:
            import ctypes
            from ctypes import wintypes

            pt = wintypes.POINT()
            if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
                return int(pt.x), int(pt.y)
        except Exception:
            pass
        return (0, 0)

    def arm_at_current(self) -> None:
        self._expected_pos = self._cursor_fn()
        self.tripped_reason = ""

    def update_expected(self, x: int, y: int) -> None:
        self._expected_pos = (int(x), int(y))

    def check_interrupted(self) -> tuple[bool, str]:
        if self._expected_pos is None:
            return False, ""
        cx, cy = self._cursor_fn()
        ex, ey = self._expected_pos
        limit = self.TOLERANCE_PX.get(self.tolerance, 28)
        dist = ((cx - ex) ** 2 + (cy - ey) ** 2) ** 0.5
        if dist > limit:
            self.tripped_reason = f"Physical pointer moved ({dist:.0f}px > {limit}px {self.tolerance} tolerance); paused."
            return True, self.tripped_reason
        return False, ""
