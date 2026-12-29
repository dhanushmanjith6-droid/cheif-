"""Chief v2.0 Deterministic FastRouter, Multi-Command Splitter & Local Safety Decider (Pillar 1).

Handles high-frequency desktop, web, media, typing, Paint, Studio Art, and Screen Explain
commands in 0ms without invoking an LLM — AND cleanly splits multi-command sentences
("open notepad and write hello and open paint and draw a 3D cube") into ordered sub-tasks.
"""

from __future__ import annotations

import re
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import quote, quote_plus

MODES: tuple[str, ...] = ("drive", "dry-run", "guide", "background")

_TYPO_FIXES: tuple[tuple[str, str], ...] = (
    (r"\b(?:cheif|sheef|chif|chife|chieff)\b", "chief"),
    # WhatsApp phonetic / Whisper mishearings
    (r"\b(?:what'?s\s*up|what\s+up|wassup|wat\s*sup|watsapp|whats\s+app|watch\s+app|whatapp)\b", "whatsapp"),
    (r"\b(open|launch|start|go\s+to|check|in|on)\s+(?:watch\s+that|or\s+so|what\s+that|whats\s+that)\b", r"\1 whatsapp"),
    (r"\byou\s+tube\b", "youtube"),
    (r"\b(?:youtbe|yutube|utube|youtub)\b", "youtube"),
    (r"\b(?:musuc|musik|muisc)\b", "music"),
    (r"\b(?:spot\s+if\s+i|spotty\s+fly|spotfy|spotifi)\b", "spotify"),
    (r"\b(?:crome|chome)\b", "chrome"),
    (r"\bnote\s+pad\b", "notepad"),
    (r"\b(?:3\s*d|three\s+d)\b", "3D"),
    (r"\b3D\s+paint\b", "paint 3D"),
    (r"\bpaint\s+3D\b", "paint 3D"),
    (r"\b(?:ms\s+paint|m\.s\.\s+paint)\b", "paint"),
    # Adobe & creative mishearings
    (r"\b(?:a\s+dobe|adobi|hadobi|abode|a\s+doby)\b", "adobe"),
    (r"\bfire\s+fly\b", "firefly"),
    (r"\bphoto\s+shop\b", "photoshop"),
    (r"\b(?:premier\s+pro|adobe\s+premier)\b", "premiere pro"),
    (r"\bafter\s+effect\b", "after effects"),
    (r"\bclip\s+champ\b", "clipchamp"),
    (r"\b(?:ani\s+may|animes)\b", "anime"),
    # Indian language / music mishearings
    (r"\bjagant\s+song\b", "telugu song"),
    (r"\b(?:tel+u+g+u+|telgu|telegu)\b", "telugu"),
    (r"\b(?:goggle|gogle)\b", "google"),
    (r"\b(?:gmial|gmal|gamil)\b", "gmail"),
    (r"\bskroll\b", "scroll"),
    (r"\bnext\s+tap\b", "next tab"),
    (r"\b(?:shin\s+chan|shinchan|sin\s+chan)\b", "Shin-chan"),
)

# Explicit web-only sites (installed desktop/Store apps like Spotify, WhatsApp, YouTube PWA are checked FIRST in launch_app)
_WEB_ONLY_SITES: dict[str, str] = {
    "youtube music": "https://music.youtube.com",
    "yt music": "https://music.youtube.com",
    "gmail": "https://mail.google.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "whatsapp web": "https://web.whatsapp.com",
    "adobe firefly": "https://firefly.adobe.com",
    "firefly": "https://firefly.adobe.com",
    "adobe podcast": "https://podcast.adobe.com",
    "photoshop web": "https://photoshop.adobe.com",
}
_KNOWN_SITES = _WEB_ONLY_SITES

_KNOWN_APPS: frozenset[str] = frozenset(
    {
        "paint", "ms paint", "mspaint",
        "paint 3d", "3d paint", "paint3d",
        "whatsapp",
        "adobe", "adobe express", "adobe video", "adobe video editor", "adobe ai",
        "adobe firefly", "firefly",
        "premiere", "premiere pro", "adobe premiere", "adobe premiere pro",
        "photoshop", "adobe photoshop",
        "after effects", "adobe after effects",
        "adobe animate", "illustrator", "adobe illustrator", "clipchamp",
        "notepad", "calculator", "calc",
        "chrome", "google chrome", "edge", "microsoft edge", "explorer",
        "file explorer", "cmd", "command prompt", "powershell", "task manager",
    }
)

_ZERO_MODEL_KEYS: dict[str, list[str]] = {
    "next tab": ["ctrl", "tab"],
    "prev tab": ["ctrl", "shift", "tab"],
    "previous tab": ["ctrl", "shift", "tab"],
    "new tab": ["ctrl", "t"],
    "open new tab": ["ctrl", "t"],
    "close tab": ["ctrl", "w"],
    "close this tab": ["ctrl", "w"],
    "reopen tab": ["ctrl", "shift", "t"],
    "go back": ["alt", "left"],
    "go forward": ["alt", "right"],
    "refresh": ["f5"],
    "reload": ["f5"],
    "copy": ["ctrl", "c"],
    "paste": ["ctrl", "v"],
    "save": ["ctrl", "s"],
    "undo": ["ctrl", "z"],
    "redo": ["ctrl", "y"],
    "select all": ["ctrl", "a"],
    "zoom in": ["ctrl", "+"],
    "zoom out": ["ctrl", "-"],
    "full screen": ["f11"],
    "fullscreen": ["f11"],
    "mute": ["volumemute"],
    "unmute": ["volumemute"],
    "volume up": ["volumeup"],
    "volume down": ["volumedown"],
    "pause music": ["playpause"],
    "play pause": ["playpause"],
    "next song": ["nexttrack"],
    "skip song": ["nexttrack"],
    "previous song": ["prevtrack"],
    "switch window": ["alt", "tab"],
    "show desktop": ["win", "d"],
}

_MODE_PHRASES: dict[str, str] = {
    "drive mode": "drive",
    "dry run": "dry-run",
    "dry-run": "dry-run",
    "dry run mode": "dry-run",
    "guide mode": "guide",
    "background mode": "background",
}

_STOP_PHRASES: frozenset[str] = frozenset({"stop", "stop everything", "emergency stop", "abort", "cancel"})

_POSITIONAL_RE = re.compile(
    r"\b(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|last|this|that|here|"
    r"on\s+screen|top|bottom|left|right|center|middle|corner|position|row|column|link|thumbnail|card)\b",
    re.I,
)

_EXPLAIN_SCREEN_RE = re.compile(
    r"\b(?:explain|describe|summarize|read|analyze|see|look(?:\s+at)?|check|what(?:'s|\s+is|\s+are)|can\s+you\s+see)\b.*"
    r"\b(?:screen|page|window|showing|displayed|looking\s+at|on\s+my\s+screen|content|this\s+(?:page|screen|window|error|video|song))\b",
    re.I,
)

_REFINEMENT_RE = re.compile(
    r"\b(?:make\s+it\s+more\s+accurate|more\s+accurate|improve\s+(?:it|the\s+(?:image|drawing|picture))|"
    r"refine\s+(?:it|the\s+(?:image|drawing))|draw\s+it\s+better|make\s+it\s+better)\b",
    re.I,
)

_GEOMETRY_WORDS = (
    "circle", "cube", "3d shape", "3d cube", "3d box", "pyramid", "3d pyramid",
    "cylinder", "3d cylinder", "sphere", "3d sphere", "cone", "3d cone",
    "torus", "3d torus", "donut", "prism", "ball", "square", "rectangle",
    "triangle", "star", "line", "arrow", "heart",
)

_3D_WORDS = (
    "3d", "cube", "sphere", "pyramid", "cylinder", "cone", "torus", "donut", "prism",
)

_ACTION_VERB = (
    r"(?:open|launch|start|close|click|double\s+click|right\s+click|type|write|"
    r"compose|send|mail|email|reply|fill|search|google|find|play|watch|listen|draw|sketch|"
    r"paint|create|make|generate|animate|edit|explain|describe|summarize|read|scroll|press|"
    r"hit|tap|go\s+to|navigate|copy|paste|save|switch|minimize|maximize|select|"
    r"delete|clear|calculate|compute|mute|unmute|increase|decrease|raise|lower|reduce|set|dim|"
    r"zoom|refresh|reload|wait|pause|resume|show|tell|ask|focus|drag|undo|redo|remind|remember|check|take)"
)

_POLITE_LEAD_RE = re.compile(
    r"^(?:(?:please|can\s+you|could\s+you|would\s+you|kindly|just)\s+)+",
    re.I,
)
_BRIGHT_SET_RE = re.compile(r"^(?:set\s+(?:the\s+|screen\s+)?brightness\s+(?:to\s+)?|brightness\s+(?:to\s+)?)(\d{1,3})\s*%?(?:\s*percent)?$", re.I)
_BRIGHT_UP_RE = re.compile(
    r"^(?:(?:increase|raise|turn\s+up|boost|up|more)\s+(?:the\s+|screen\s+)?brightness|brightness\s+(?:up|higher|increase|more)|(?:make\s+(?:the\s+)?screen\s+)?brighter)(?:\s+by\s+(\d{1,2})\s*%?)?$",
    re.I,
)
_BRIGHT_DOWN_RE = re.compile(
    r"^(?:(?:decrease|lower|reduce|turn\s+down|less)\s+(?:the\s+|screen\s+)?brightness|brightness\s+(?:down|lower|decrease|less)|dim(?:\s+(?:the\s+)?screen)?|dimmer)(?:\s+by\s+(\d{1,2})\s*%?)?$",
    re.I,
)
_VOL_SET_RE = re.compile(r"^(?:set\s+(?:the\s+)?(?:volume|sound|audio)\s+(?:to\s+)?|(?:volume|sound)\s+(?:to\s+)?)(\d{1,3})\s*%?(?:\s*percent)?$", re.I)
_VOL_UP_RE = re.compile(
    r"^(?:(?:increase|raise|turn\s+up|boost|up|more)\s+(?:the\s+)?(?:volume|sound|audio)|(?:volume|sound)\s+(?:up|higher|increase|more)|louder)(?:\s+by\s+(\d{1,2})\s*%?)?$",
    re.I,
)
_VOL_DOWN_RE = re.compile(
    r"^(?:(?:decrease|lower|reduce|turn\s+down|less)\s+(?:the\s+)?(?:volume|sound|audio)|(?:volume|sound)\s+(?:down|lower|decrease|less)|quieter|softer)(?:\s+by\s+(\d{1,2})\s*%?)?$",
    re.I,
)
_MUTE_RE = re.compile(r"^mute(?:\s+(?:the\s+)?(?:volume|sound|audio|pc|system|speakers?))?$", re.I)
_UNMUTE_RE = re.compile(r"^unmute(?:\s+(?:the\s+)?(?:volume|sound|audio|pc|system|speakers?))?$", re.I)
_MEDIA_PLAY_PAUSE_RE = re.compile(
    r"^(?:pause|unpause|resume|play\s*/?\s*pause|continue)(?:\s+(?:the\s+|this\s+)?(?:video|song|music|track|audio|playback|playing|it))?$",
    re.I,
)
_MEDIA_NEXT_RE = re.compile(
    r"^(?:(?:play\s+|go\s+to\s+)?next(?:\s+(?:video|song|track|one))?|skip(?:\s+(?:this|the)?\s*(?:video|song|track|one))?)$",
    re.I,
)
_MEDIA_PREV_RE = re.compile(
    r"^(?:(?:play\s+|go\s+to\s+)?(?:previous|prev)(?:\s+(?:video|song|track|one))?|last\s+(?:video|song|track))$",
    re.I,
)
_MEDIA_FWD_RE = re.compile(r"^(?:fast\s+forward|forward|skip\s+forward|seek\s+forward)(?:\s+\d+\s*(?:s|sec|seconds?))?$", re.I)
_MEDIA_REW_RE = re.compile(r"^(?:rewind|skip\s+back(?:ward)?|seek\s+back(?:ward)?|go\s+back\s+\d+\s*(?:s|sec|seconds?))$", re.I)
_UIA_SELECT_RE = re.compile(
    r"^(?:select|choose|pick|tap|click(?:\s+on)?)\s+(?:the\s+)?(.+?)$",
    re.I,
)
_PLAY_ON_SCREEN_RE = re.compile(
    r"^(?:play|open|watch|select)\s+(?:the\s+)?(?:song\s+|video\s+)?(.+?)\s+(?:on\s+(?:my\s+)?screen|from\s+(?:my\s+)?screen|shown\s+on\s+screen)$",
    re.I,
)
_PURE_ORDINAL_RE = re.compile(
    r"^(?:the\s+)?(?:first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th|last|top|bottom|left|right|next|previous)\b",
    re.I,
)
_MAIL_RE = re.compile(
    r"^(?:(?:send|write|compose|draft)\s+(?:an?\s+)?(?:e-?mail|mail|gmail)\b.*|(?:mail|email)\s+to\s+.+)$",
    re.I,
)

_TIME_RE = re.compile(r"^(?:what(?:'s|\s+is)\s+the\s+time|what\s+time\s+is\s+it|tell\s+me\s+the\s+time|current\s+time|time\s+now|time\s+please)$", re.I)
_DATE_RE = re.compile(r"^(?:what(?:'s|\s+is)\s+(?:today'?s\s+)?date|what\s+day\s+is\s+(?:it|today)|today'?s\s+date|current\s+date)$", re.I)
_IDENTITY_RE = re.compile(r"^(?:who\s+are\s+you|what(?:'s|\s+is)\s+your\s+name|who\s+(?:made|created|built)\s+you|introduce\s+yourself)$", re.I)
_BATTERY_RE = re.compile(r"^(?:what(?:'s|\s+is)\s+(?:my\s+|the\s+)?battery(?:\s+(?:level|status|percentage))?|check\s+(?:my\s+)?battery|how\s+much\s+battery|battery\s+(?:level|status|check))$", re.I)
_SYS_STATUS_RE = re.compile(
    r"^(?:how(?:'s|\s+is)\s+my\s+(?:pc|laptop|computer|system)|system\s+status|pc\s+status|check\s+(?:my\s+)?(?:pc|system|cpu|ram|memory|disk|storage)|how\s+much\s+(?:ram|memory|disk|storage))",
    re.I,
)
_WEATHER_RE = re.compile(
    r"^(?:(?:what(?:'s|\s+is)\s+the\s+)?weather|how(?:'s|\s+is)\s+the\s+weather|is\s+it\s+(?:going\s+to\s+)?rain(?:ing)?)(?:\s+(?:like\s+)?(?:in|at|for)\s+([a-zA-Z\s]{2,40}))?(?:\s+today|\s+now)?$",
    re.I,
)
_REMIND_SET_RE = re.compile(r"^(?:remind\s+me|set\s+a\s+reminder(?:\s+to|\s+for)?)\s+(.+)$", re.I)
_REMIND_LIST_RE = re.compile(r"^(?:(?:show|list|what\s+are)\s+(?:my\s+)?reminders|my\s+reminders|any\s+reminders)$", re.I)
_REMEMBER_RE = re.compile(r"^(?:remember(?:\s+that)?|don'?t\s+forget(?:\s+that)?|keep\s+in\s+mind(?:\s+that)?)\s+(.+)$", re.I)
_RECALL_RE = re.compile(r"^(?:what\s+do\s+you\s+remember|what\s+do\s+you\s+know\s+about\s+me|(?:show|list)\s+(?:my\s+)?memor(?:y|ies))$", re.I)
_SCREENSHOT_RE = re.compile(r"^(?:take\s+a\s+screenshot|take\s+screenshot|capture\s+(?:a\s+)?screenshot|save\s+(?:a\s+)?screenshot)$", re.I)
_CHAT_START_RE = re.compile(
    r"^(?:hi|hello|hey|good\s+(?:morning|afternoon|evening|night)|how\s+are\s+you|thank(?:s|\s+you)|"
    r"who\s+is|who\s+was|what\s+is|what\s+are|what\s+was|why\s+|when\s+was|when\s+is|where\s+is|"
    r"how\s+(?:does|do|can|to|many|much|old|far|long)|tell\s+me|can\s+you\s+explain|explain\s+|"
    r"define\s+|meaning\s+of|give\s+me\s+(?:a|an|some)|suggest\s+|recommend\s+|compare\s+|translate\s+)\b",
    re.I,
)
_SCREEN_REF_RE = re.compile(
    r"\b(?:screen|page|window|tab|displayed|showing|here|on\s+screen|on\s+my\s+screen|looking\s+at|"
    r"this\s+(?:image|button|link|error|video|song|track|window|page|screen|item|app))\b",
    re.I,
)

_COMPOUND_SPLIT_RE = re.compile(
    rf"(?:\s+(?:and\s+then|and\s+also|and|then|after\s+that|also|plus|next)\s+|;\s*|,\s+(?:(?:and|then|also)\s+)?)(?={_ACTION_VERB}\b)",
    re.I,
)

_IMPLICIT_PAIR_RE = re.compile(
    r"^(open\s+(?:ms\s+)?(?:paint\s+3d|3d\s+paint|paint|notepad|calculator|calc|chrome|edge|youtube|gmail|spotify|whatsapp|adobe(?:\s+express|\s+firefly)?|explorer))\s+"
    rf"({_ACTION_VERB}\b.+)$",
    re.I,
)

_ORGANIC_VIDEO_ID_RE = re.compile(r'"videoRenderer":\{"videoId":"([A-Za-z0-9_-]{11})"')
_LOCAL_FILE_EXT_RE = re.compile(
    r"^.+?\.(?:pdf|txt|md|doc|docx|xls|xlsx|csv|ppt|pptx|png|jpg|jpeg|gif|webp|svg|mp3|wav|mp4|mkv|avi|zip|rar|7z|py|js|ts|json|yaml|yml|html|css|log)$",
    re.I,
)
_KNOWN_WIN_FOLDERS: frozenset[str] = frozenset(
    {
        "downloads", "download", "documents", "docs", "desktop", "pictures", "photos",
        "videos", "movies", "music", "onedrive", "c drive", "local disk c", "d drive", "local disk d",
    }
)
_FILE_EXPLORER_GENERIC_RE = re.compile(
    r"^(?:open|launch|show|go\s+to)\s+(?:my\s+|the\s+)?(?:files?|folders?|documents?|file\s+explorer|windows\s+explorer|explorer|this\s+pc|my\s+computer)$",
    re.I,
)
_FILE_OPEN_RE = re.compile(
    r"^(?:open|launch|show)\s+(?:my\s+|the\s+)?(?:(?:file|folder|document|directory)\s+(?:named\s+|called\s+)?(.+?)|(.+?)\s+(?:file|folder|document|directory))(?:\s+in\s+(?:file\s+)?explorer)?$",
    re.I,
)
_FILE_SEARCH_RE = re.compile(
    r"^(?:(?:find|locate|search(?:\s+for)?)\s+(?:my\s+|the\s+)?(?:file|folder|document|files)\s+(?:named\s+|called\s+)?(.+?)|"
    r"(?:find|locate|search(?:\s+for)?)\s+(.+?)\s+in\s+(?:my\s+)?(?:files|folders|documents|(?:file\s+|windows\s+)?explorer)|"
    r"search\s+(?:in\s+)?(?:file\s+|windows\s+)?explorer\s+(?:for\s+)?(.+?))$",
    re.I,
)

_VIDEO_ID_RE = re.compile(r'"videoId":"([A-Za-z0-9_-]{11})"')


@dataclass(frozen=True)
class PaintSpec:
    shape_kind: str
    is_geometry: bool
    use_paint3d: bool = False


@dataclass(frozen=True)
class RouteResult:
    kind: str  # "instant" | "local_reply" | "uia_click" | "mail" | "office" | "multitask" | "task_control" | "chat" | "mode" | "stop" | "explain" | "paint" | "art" | "anime" | "refine" | "planner"
    actions: list[dict] = field(default_factory=list)
    mode: str | None = None
    paint: PaintSpec | None = None
    subject: str = ""
    hint: str = ""
    intent_type: str = ""  # office_presentation | office_spreadsheet | office_document | desktop_app_launch | browser_navigation | image_generation | file_operation | research_task | multitask_parallel | task_control
    slide_count: int = 0


_NUM_WORDS: dict[str, int] = {
    "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
}

_TASK_CTRL_RE = re.compile(
    r"^(?:(?:pause|resume|prioritize|cancel|stop)\s+(?:the\s+)?(?:research|excel|word|powerpoint|presentation|file\s+organization|task\b|all\s+tasks|current\s+task)|"
    r"show\s+(?:my\s+)?running\s+tasks|continue\s+(?:with\s+)?(?:the\s+)?next\s+task|what\s+are\s+you\s+doing(?:\s+now)?)",
    re.I,
)

_MULTITASK_WHILE_RE = re.compile(
    r"\bwhile(?:\s+you)?\b",
    re.I,
)

_OFFICE_COMPOUND_PREFIX_RE = re.compile(
    r"^(?:open|launch|start)\s+(?:microsoft\s+|ms\s+)?(powerpoint|excel|word)(?:\s+desktop(?:\s+app)?)?\s+(?:and\s+(?:then\s+)?)?(.+)$",
    re.I,
)


def extract_slide_count(text: str, default: int = 6) -> int:
    """Parse requested slide count ('five-slide', '5 slides', '10-slide', etc.), clamped to 3..20."""
    low = str(text or "").lower()
    m_num = re.search(r"\b(\d{1,2})[\s-]+slides?\b", low)
    if m_num:
        return max(3, min(20, int(m_num.group(1))))
    for word, val in _NUM_WORDS.items():
        if re.search(rf"\b{word}[\s-]+slides?\b", low):
            return max(3, min(20, val))
    return default


def normalize_command_text(text: str) -> str:
    s = " ".join(str(text or "").strip().split())
    for pat, repl in _TYPO_FIXES:
        s = re.sub(pat, repl, s, flags=re.I)
    return s.strip()


_YT_CACHE: dict[str, str] = {}


def resolve_youtube_watch_url(query: str, *, opener=None, timeout_s: float = 3.2) -> str:
    """Resolve the #1 ORGANIC YouTube video URL (skipping promoted/ad videoId slots)."""
    q = str(query or "").strip()
    search_url = f"https://www.youtube.com/results?search_query={quote_plus(q)}"
    if not q:
        return "https://music.youtube.com"
    cache_key = q.lower()
    if opener is None and cache_key in _YT_CACHE:
        return _YT_CACHE[cache_key]
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    try:
        if opener is None:
            from .providers import get_http_client

            client = get_http_client()
            if client is not None:
                buf = ""
                with client.stream("GET", search_url, headers=headers, timeout=timeout_s) as resp:
                    for chunk in resp.iter_text(chunk_size=16384):
                        buf += chunk
                        m = _ORGANIC_VIDEO_ID_RE.search(buf)
                        if m:
                            url = f"https://www.youtube.com/watch?v={m.group(1)}"
                            if len(_YT_CACHE) > 64:
                                _YT_CACHE.clear()
                            _YT_CACHE[cache_key] = url
                            return url
                        if len(buf) > 1_200_000:
                            break
                m_fb = _VIDEO_ID_RE.search(buf)
                if m_fb:
                    url = f"https://www.youtube.com/watch?v={m_fb.group(1)}"
                    _YT_CACHE[cache_key] = url
                    return url
                return search_url
        req = urllib.request.Request(search_url, headers=headers)
        open_fn = opener or urllib.request.urlopen
        with open_fn(req, timeout=timeout_s) as resp:
            html = resp.read().decode("utf-8", errors="ignore")
        m = _ORGANIC_VIDEO_ID_RE.search(html) or _VIDEO_ID_RE.search(html)
        if m:
            url = f"https://www.youtube.com/watch?v={m.group(1)}"
            if opener is None:
                _YT_CACHE[cache_key] = url
            return url
    except Exception:
        pass
    return search_url


def split_commands(text: str) -> list[str]:
    """Split multi-command instructions into ordered steps, preserving unified Office, multitask & task-control requests."""
    norm = normalize_command_text(text)
    if not norm:
        return []
    # Keep parallel 'while' multitasking requests and multi-clause task-control chains intact for MultiTaskManager
    if _MULTITASK_WHILE_RE.search(norm) and re.search(
        r"\b(?:research|organiz|downloads|csv|excel|word|pdf|powerpoint|presentation|report|analyz|files?)\b",
        norm,
        re.I,
    ):
        return [norm]
    if _TASK_CTRL_RE.match(norm):
        return [norm]

    raw_parts = [p.strip(" ,.;") for p in _COMPOUND_SPLIT_RE.split(norm) if p and p.strip(" ,.;")]
    expanded: list[str] = []
    for p in raw_parts:
        m = _IMPLICIT_PAIR_RE.match(p)
        if m:
            expanded.append(m.group(1).strip())
            expanded.append(m.group(2).strip())
        else:
            expanded.append(p)

    # Merge natural single-intent pairs (open office + create doc/deck; open paint + draw X; open youtube + play X)
    merged: list[str] = []
    i = 0
    while i < len(expanded):
        cur = expanded[i]
        low = cur.lower()
        if (
            i + 1 < len(expanded)
            and re.fullmatch(r"(?:open|launch|start)\s+(?:microsoft\s+|ms\s+)?(?:powerpoint|excel|word)(?:\s+desktop(?:\s+app)?)?", low)
            and re.match(r"^(?:create|make|generate|build|prepare|write|draft)\b", expanded[i + 1].strip(), re.I)
        ):
            merged.append(f"{cur} and {expanded[i + 1]}")
            i += 2
        elif (
            i + 1 < len(expanded)
            and low in ("open paint", "open ms paint", "open mspaint", "launch paint", "open paint 3d", "open 3d paint", "launch paint 3d")
            and expanded[i + 1].lower().startswith(("draw ", "sketch ", "paint ", "make ", "create "))
        ):
            merged.append(f"{cur} and {expanded[i + 1]}")
            i += 2
        elif (
            i + 1 < len(expanded)
            and low in ("open adobe", "open adobe express", "open adobe firefly", "launch adobe")
            and expanded[i + 1].lower().startswith(("create ", "make ", "generate ", "edit ", "animate ", "draw "))
        ):
            merged.append(f"{cur} and {expanded[i + 1]}")
            i += 2
        elif (
            i + 1 < len(expanded)
            and low in ("open youtube", "launch youtube", "go to youtube", "open youtube music", "launch youtube music")
            and expanded[i + 1].lower().startswith(("play ", "watch "))
        ):
            merged.append(f"{expanded[i + 1]} on youtube")
            i += 2
        else:
            merged.append(cur)
            i += 1
    return merged


def _canonical_shape(cleaned: str, low: str) -> str:
    """Extract a clean geometry shape name even if Whisper added filler words."""
    # Check specific 3D shapes first
    for kw, canon in (
        ("cylinder", "3d cylinder"),
        ("pyramid", "3d pyramid"),
        ("sphere", "3d sphere"),
        ("cone", "3d cone"),
        ("torus", "3d torus"),
        ("donut", "3d torus"),
        ("prism", "3d prism"),
        ("cube", "3d cube"),
        ("box", "3d cube"),
        ("ball", "3d sphere"),
        ("3d shape", "3d cube"),
        ("3d", "3d cube"),
        ("rectangle", "rectangle"),
        ("square", "square"),
        ("triangle", "triangle"),
        ("circle", "circle"),
        ("star", "star"),
        ("heart", "heart"),
        ("arrow", "arrow"),
        ("line", "line"),
    ):
        if kw in low:
            if kw in ("3d", "3d shape"):
                # Don't clobber custom 3D subjects like "3d house"
                custom = re.sub(r"\b(?:3d|shape|draw|sketch|make|create)\b", "", cleaned, flags=re.I).strip()
                if custom and len(custom) >= 3 and custom not in ("a", "an", "the", "in"):
                    return cleaned
            return canon
    return cleaned or "circle"


def parse_paint_spec(text: str, active_window: str = "") -> PaintSpec | None:
    low = normalize_command_text(text).lower()
    mentions_paint3d = ("paint 3d" in low) or ("3d paint" in low) or ("paint3d" in low)
    mentions_2d_only = ("in ms paint" in low) or ("classic paint" in low) or ("2d paint" in low)
    mentions_paint = mentions_paint3d or ("in paint" in low) or ("on paint" in low) or ("open paint" in low) or ("mspaint" in low)
    win_low = (active_window or "").lower()
    paint3d_open = "paint 3d" in win_low
    paint_open = "paint" in win_low and "chief" not in win_low

    is_draw_intent = bool(
        re.search(
            r"\b(?:draw|sketch|make|create|render|circle|cube|3d|pyramid|cylinder|sphere|cone|torus|donut|prism|square|rectangle|triangle|star|line|arrow|heart|not\s+on\s+canvas)\b",
            low,
        )
    )
    is_3d_request = any(w in low for w in _3D_WORDS)
    is_geom = any(g in low for g in _GEOMETRY_WORDS)

    if not mentions_paint and not (paint_open and is_geom):
        # Even if Paint isn't open or mentioned, explicit "draw/create a 3D <shape/object>" routes to Paint 3D
        if is_3d_request and re.search(r"\b(?:draw|sketch|make|create|render)\b", low) and not re.search(r"\b(?:anime|video|adobe|email|code|script)\b", low):
            cleaned_3d = re.sub(r"^(?:draw|sketch|create|make|render|paint)\s+(?:me\s+)?(?:an?\s+)?", "", low, flags=re.I).strip(" ,.!?")
            shape = _canonical_shape(cleaned_3d, low) if is_geom else (cleaned_3d or "3d cube")
            return PaintSpec(shape_kind=shape, is_geometry=is_geom, use_paint3d=True)
        return None
    if not is_draw_intent:
        return None

    use_paint3d = (mentions_paint3d or (paint3d_open and not mentions_paint) or is_3d_request) and not mentions_2d_only
    cleaned = re.sub(r"\b(?:open|launch|start)\s+(?:ms\s+)?paint(?:\s+3d)?\s*(?:and\s+then|and|then)?\s*", "", low, flags=re.I)
    cleaned = re.sub(r"\b(?:in|on)\s+(?:ms\s+)?paint(?:\s+3d)?(?:\s+not\s+on\s+canvas)?\b", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\b(?:3d\s+paint|paint3d)\b", "", cleaned, flags=re.I)
    cleaned = re.sub(r"^(?:draw|sketch|create|make|paint|render)\s+(?:me\s+)?(?:an?\s+)?", "", cleaned, flags=re.I).strip(" ,.!?")
    if is_geom:
        # Remove ASR filler words cleanly for recognized geometric shapes
        cleaned = _canonical_shape(cleaned, low)
    elif not cleaned:
        cleaned = "3d cube" if use_paint3d else "circle"
    return PaintSpec(shape_kind=cleaned, is_geometry=is_geom, use_paint3d=use_paint3d)


def route_step(
    text: str,
    *,
    active_window: str = "",
    resolve_yt_autoplay: bool = False,
) -> RouteResult:
    """Route a single step deterministically (0ms) or hand off to the visual planner."""
    norm = normalize_command_text(text)
    norm_clean = _POLITE_LEAD_RE.sub("", norm).strip() or norm
    low = norm_clean.lower().rstrip(".!?")
    if not low or low in _STOP_PHRASES:
        return RouteResult(kind="stop")
    if low in _MODE_PHRASES:
        return RouteResult(kind="mode", mode=_MODE_PHRASES[low])
    if low in ("explain screen", "explain my screen", "read screen", "read my screen") or _EXPLAIN_SCREEN_RE.search(low):
        return RouteResult(kind="explain", subject=norm_clean)
    if _REFINEMENT_RE.search(low):
        return RouteResult(kind="refine", subject=norm_clean)

    # Instant Windows Display Brightness, Master Volume & Mute controls
    m_bs = _BRIGHT_SET_RE.match(low)
    if m_bs:
        return RouteResult(kind="local_reply", subject="brightness_set", hint=m_bs.group(1))
    m_bu = _BRIGHT_UP_RE.match(low)
    if m_bu:
        return RouteResult(kind="local_reply", subject="brightness_up", hint=m_bu.group(1) or "15")
    m_bd = _BRIGHT_DOWN_RE.match(low)
    if m_bd:
        return RouteResult(kind="local_reply", subject="brightness_down", hint=m_bd.group(1) or "15")
    m_vs = _VOL_SET_RE.match(low)
    if m_vs:
        return RouteResult(kind="local_reply", subject="volume_set", hint=m_vs.group(1))
    m_vu = _VOL_UP_RE.match(low)
    if m_vu:
        return RouteResult(kind="local_reply", subject="volume_up", hint=m_vu.group(1) or "10")
    m_vd = _VOL_DOWN_RE.match(low)
    if m_vd:
        return RouteResult(kind="local_reply", subject="volume_down", hint=m_vd.group(1) or "10")
    if _MUTE_RE.match(low):
        return RouteResult(kind="local_reply", subject="mute")
    if _UNMUTE_RE.match(low):
        return RouteResult(kind="local_reply", subject="unmute")

    # Instant Global Media Transport Controls (pauses/resumes/skips YouTube, Spotify, Chrome, VLC reliably!)
    if _MEDIA_PLAY_PAUSE_RE.match(low):
        return RouteResult(kind="local_reply", subject="media_play_pause")
    if _MEDIA_NEXT_RE.match(low):
        return RouteResult(kind="local_reply", subject="media_next")
    if _MEDIA_PREV_RE.match(low):
        return RouteResult(kind="local_reply", subject="media_prev")
    if _MEDIA_FWD_RE.match(low):
        return RouteResult(kind="local_reply", subject="media_forward")
    if _MEDIA_REW_RE.match(low):
        return RouteResult(kind="local_reply", subject="media_rewind")

    # Smart Gmail compose / mail drafting ("mail to alex@gmail.com about project...")
    if _MAIL_RE.match(norm_clean.rstrip(".!?")):
        return RouteResult(kind="mail", subject=norm_clean.rstrip(".!?"))

    # Ultron-style instant sub-second local PC / Weather / Reminder / Memory intents
    if _TIME_RE.match(low):
        return RouteResult(kind="local_reply", subject="time")
    if _DATE_RE.match(low):
        return RouteResult(kind="local_reply", subject="date")
    if _IDENTITY_RE.match(low):
        return RouteResult(kind="local_reply", subject="identity")
    if _BATTERY_RE.match(low):
        return RouteResult(kind="local_reply", subject="battery")
    if _SYS_STATUS_RE.match(low):
        return RouteResult(kind="local_reply", subject="system_status")
    m_wx = _WEATHER_RE.match(low)
    if m_wx:
        return RouteResult(kind="local_reply", subject="weather", hint=(m_wx.group(1) or "").strip())
    m_rem = _REMIND_SET_RE.match(norm.rstrip(".!?"))
    if m_rem:
        return RouteResult(kind="local_reply", subject="set_reminder", hint=m_rem.group(1).strip())
    if _REMIND_LIST_RE.match(low):
        return RouteResult(kind="local_reply", subject="list_reminders")
    m_mem = _REMEMBER_RE.match(norm.rstrip(".!?"))
    if m_mem:
        return RouteResult(kind="local_reply", subject="remember", hint=m_mem.group(1).strip())
    if _RECALL_RE.match(low):
        return RouteResult(kind="local_reply", subject="recall_memory")
    if _SCREENSHOT_RE.match(low):
        return RouteResult(kind="local_reply", subject="screenshot")

    # Dedicated Adobe Video / AI Editing shortcuts
    if re.search(r"\b(?:ai\s+edit(?:ing)?|adobe\s+ai|adobe\s+firefly|open\s+firefly|firefly\s+ai)\b", low) and "anime" not in low:
        return RouteResult(kind="instant", actions=[{"do": "open", "name": "adobe firefly"}])
    if re.search(r"\b(?:video\s+edit(?:ing|or)?\s+(?:in|with|on)\s+adobe|edit\s+(?:a\s+)?video\s+(?:in|with|on)\s+adobe|open\s+adobe(?:\s+for)?\s+video(?:\s+editing)?)\b", low):
        return RouteResult(kind="instant", actions=[{"do": "open", "name": "adobe express"}])

    # Dedicated Task Control commands ("pause research, prioritize the excel task and then resume research")
    if _TASK_CTRL_RE.match(norm):
        return RouteResult(kind="task_control", intent_type="task_control", subject=norm)

    # Concurrent Multitasking commands ("Research electric vehicles while organizing my Downloads folder")
    if _MULTITASK_WHILE_RE.search(norm) and re.search(
        r"\b(?:research|organiz|downloads|csv|excel|word|pdf|powerpoint|presentation|report|analyz|files?)\b",
        norm,
        re.I,
    ):
        return RouteResult(kind="multitask", intent_type="multitask_parallel", subject=norm)

    # Microsoft Office Workflows (HIGHEST creation priority — handles both standalone AND compound "Open PowerPoint and make...")
    office_app_hint = ""
    office_body = norm
    m_off_prefix = _OFFICE_COMPOUND_PREFIX_RE.match(norm)
    if m_off_prefix:
        office_app_hint = m_off_prefix.group(1).lower()
        office_body = m_off_prefix.group(2).strip(" .!?")

    m_off_act = re.match(
        r"^(?:create|make|generate|build|prepare|write|draft)\s+(?:me\s+)?(?:an?\s+|my\s+)?(.+)$",
        office_body,
        re.I,
    )
    if m_off_act:
        body_off = m_off_act.group(1).strip(" .!?")
        if office_app_hint == "powerpoint" or re.search(
            r"\b(?:powerpoint|pptx|ppt|presentation|slides?|slide\s+deck|deck)\b",
            body_off,
            re.I,
        ):
            n_slides = extract_slide_count(body_off, default=6)
            topic = re.sub(
                r"\b(?:\d{1,2}|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty)[\s-]+slides?\b\s*",
                "",
                body_off,
                flags=re.I,
            )
            topic = re.sub(
                r"\b(?:powerpoint|pptx|ppt|presentation|slides?|slide\s+deck|deck)\b\s*(?:on|about|for|of)?\s*",
                "",
                topic,
                flags=re.I,
            ).strip(" .!?") or body_off
            return RouteResult(
                kind="office",
                hint="powerpoint",
                subject=topic,
                intent_type="office_presentation",
                slide_count=n_slides,
            )
        if office_app_hint == "excel" or re.search(
            r"\b(?:excel|spreadsheet|workbook|xlsx|dashboard|expense\s+track(?:er|ing)|budget\s+sheet|expense\s+sheet|pivot\s+table)\b",
            body_off,
            re.I,
        ):
            topic = re.sub(
                r"\b(?:excel|spreadsheet|workbook|xlsx|dashboard|budget\s+sheet|expense\s+sheet)\b\s*(?:on|about|for|of|with)?\s*",
                "",
                body_off,
                flags=re.I,
            ).strip(" .!?") or body_off
            return RouteResult(
                kind="office",
                hint="excel",
                subject=topic,
                intent_type="office_spreadsheet",
            )
        if office_app_hint == "word" or re.search(
            r"\b(?:word\s+(?:doc|document|file|report)|leave\s+letter|cover\s+letter|formal\s+letter|resume|project\s+report|lab\s+report|report|docx)\b",
            body_off,
            re.I,
        ):
            return RouteResult(
                kind="office",
                hint="word",
                subject=body_off,
                intent_type="office_document",
            )

    # Dedicated Anime Creation Pipeline (16:9 widescreen cel-shaded keyframe + optional Adobe handoff)
    if (
        re.search(r"\b(?:create|make|generate|draw|render|animate|design)\b.*\banime\b", low)
        or re.search(r"\banime\b.*\b(?:scene|character|video|edit|art|drawing|illustration|creator|studio|adobe|firefly)\b", low)
    ):
        hint = ""
        if "firefly" in low or "ai edit" in low:
            hint = "open_firefly"
        elif "adobe" in low or "video" in low or "animate" in low:
            hint = "open_adobe"
        subj = re.sub(r"\b(?:open|launch)\s+adobe(?:\s+express|\s+firefly)?\s*(?:and\s+then|and|then)?\s*", "", norm, flags=re.I)
        subj = re.sub(r"\b(?:in|with|on|using)\s+adobe(?:\s+express|\s+firefly)?\b", "", subj, flags=re.I).strip(" ,.!?")
        return RouteResult(kind="anime", subject=subj or norm, hint=hint, intent_type="image_generation")

    paint_spec = parse_paint_spec(norm, active_window)
    if paint_spec is not None:
        return RouteResult(kind="paint", paint=paint_spec, subject=paint_spec.shape_kind)

    # Zero-model keyboard/media shortcuts
    if low in _ZERO_MODEL_KEYS:
        return RouteResult(kind="instant", actions=[{"do": "key", "keys": list(_ZERO_MODEL_KEYS[low])}])

    # Safe app closing with Ultron spoken yes/cancel confirmation gate
    m_close = re.fullmatch(r"close\s+(?:the\s+)?([a-z0-9][a-z0-9 ._-]{1,36}?)(?:\s+app)?", low)
    if m_close and m_close.group(1).strip() not in ("tab", "this tab", "window", "this window", "that", "it"):
        return RouteResult(kind="local_reply", subject="close_app", hint=m_close.group(1).strip())

    # Scroll commands
    if re.fullmatch(r"scroll\s+down(?:\s+a\s+lot)?", low):
        return RouteResult(kind="instant", actions=[{"do": "scroll", "amount": -720 if "lot" in low else -360}])
    if re.fullmatch(r"scroll\s+up(?:\s+a\s+lot)?", low):
        return RouteResult(kind="instant", actions=[{"do": "scroll", "amount": 720 if "lot" in low else 360}])

    # Named on-screen selection ("select Believer", "click Settings", "play Naatu Naatu on my screen") -> instant UIA!
    m_pos_named = _PLAY_ON_SCREEN_RE.match(norm_clean.rstrip(".!?"))
    if m_pos_named:
        lbl = m_pos_named.group(1).strip(" ,.!?\"'")
        if lbl and not _PURE_ORDINAL_RE.match(lbl) and not re.search(r"\b(?:button|icon|corner|row|column)\b", lbl, re.I):
            return RouteResult(kind="uia_click", subject=lbl)

    m_sel = _UIA_SELECT_RE.match(norm_clean.rstrip(".!?"))
    if m_sel:
        lbl = m_sel.group(1).strip(" ,.!?\"'")
        lbl_low = lbl.lower()
        if (
            lbl
            and lbl_low not in ("all", "everything")
            and "on screen" not in lbl_low
            and "on my screen" not in lbl_low
            and not _PURE_ORDINAL_RE.match(lbl_low)
            and not re.search(r"\b(?:corner|top|bottom|left|right|middle|center|here|there|position)\b", lbl_low)
        ):
            return RouteResult(kind="uia_click", subject=lbl)

    # Positional on-screen targets ALWAYS go to visual planner (never hijacked into search URL!)
    if _POSITIONAL_RE.search(low) and low.startswith(("play ", "open ", "click ", "watch ")):
        return RouteResult(
            kind="planner",
            hint="Click directly on the matching visible item at the requested position on screen; do NOT open a search URL.",
        )

    # Windows File Explorer local file/folder open & search (NEVER leaks file requests to Google!)
    if _FILE_EXPLORER_GENERIC_RE.match(low):
        if "documents" in low:
            return RouteResult(kind="local_reply", subject="file_open", hint="documents", intent_type="file_operation")
        return RouteResult(kind="local_reply", subject="file_explorer", hint="", intent_type="file_operation")

    m_fsearch = _FILE_SEARCH_RE.match(norm_clean.rstrip(".!?"))
    if m_fsearch:
        fq = (m_fsearch.group(1) or m_fsearch.group(2) or m_fsearch.group(3) or "").strip(" \"'")
        if fq:
            return RouteResult(kind="local_reply", subject="file_search", hint=fq, intent_type="file_operation")

    m_fopen = _FILE_OPEN_RE.match(norm_clean.rstrip(".!?"))
    if m_fopen:
        fq = (m_fopen.group(1) or m_fopen.group(2) or "").strip(" \"'")
        if fq and not _POSITIONAL_RE.search(fq):
            return RouteResult(kind="local_reply", subject="file_open", hint=fq, intent_type="file_operation")

    # Explicit "open <X> in chrome / browser" -> open directly in browser
    m_open_web = re.fullmatch(r"(?:open|launch|go\s+to)\s+(?:the\s+)?(.+?)\s+(?:in|on)\s+(?:chrome|google\s+chrome|edge|browser)", low)
    if m_open_web:
        tgt = m_open_web.group(1).strip()
        web_map = {
            "youtube": "https://www.youtube.com",
            "spotify": "https://open.spotify.com",
            "whatsapp": "https://web.whatsapp.com",
            "gmail": "https://mail.google.com",
            "google": "https://www.google.com",
            "github": "https://github.com",
            "netflix": "https://www.netflix.com",
            "instagram": "https://www.instagram.com",
        }
        url = web_map.get(tgt) or (f"https://www.{tgt}.com" if re.fullmatch(r"[a-z0-9-]{2,30}", tgt) else f"https://www.google.com/search?q={quote_plus(tgt)}")
        return RouteResult(kind="instant", actions=[{"do": "open", "name": url}], intent_type="browser_navigation")

    # Direct open: check Windows folders & local filenames FIRST, then explicit desktop apps (NO Google search fallback!)
    m_open = re.fullmatch(
        r"(?:open|launch|start|go\s+to)\s+(?:the\s+|my\s+)?(.+?)(?:\s+desktop(?:\s+app(?:lication)?)?|\s+app(?:lication)?|\s+website|\s+site)?",
        low,
    )
    if m_open:
        tgt = m_open.group(1).strip()
        explicit_web = low.endswith((" website", " site")) or tgt.startswith(("http://", "https://", "www."))
        explicit_desktop = bool(re.search(r"\b(?:desktop|app|application)\b", low))
        if not explicit_web:
            if tgt in _KNOWN_WIN_FOLDERS:
                return RouteResult(kind="local_reply", subject="file_open", hint=tgt, intent_type="file_operation")
            if _LOCAL_FILE_EXT_RE.match(tgt) and not tgt.endswith((".com", ".org", ".net", ".io", ".ai", ".in", ".edu", ".gov")):
                return RouteResult(kind="local_reply", subject="file_open", hint=tgt, intent_type="file_operation")
        if explicit_web and tgt in _WEB_ONLY_SITES:
            return RouteResult(kind="instant", actions=[{"do": "open", "name": _WEB_ONLY_SITES[tgt]}], intent_type="browser_navigation")
        if not explicit_desktop and tgt in _WEB_ONLY_SITES:
            return RouteResult(kind="instant", actions=[{"do": "open", "name": _WEB_ONLY_SITES[tgt]}], intent_type="browser_navigation")
        if explicit_web and tgt.startswith(("http://", "https://", "www.")):
            url = tgt if tgt.startswith(("http://", "https://")) else f"https://{tgt}"
            return RouteResult(kind="instant", actions=[{"do": "open", "name": url}], intent_type="browser_navigation")
        if tgt in _KNOWN_APPS or explicit_desktop:
            return RouteResult(
                kind="instant",
                actions=[{"do": "open", "name": tgt, "desktop_only": True}],
                intent_type="desktop_app_launch",
            )
        if 1 <= len(tgt.split()) <= 4 and not _POSITIONAL_RE.search(tgt) and not re.search(r"\b(?:file|folder|document|email|mail|tab|page|video|song)\b", tgt):
            return RouteResult(
                kind="instant",
                actions=[{"do": "open", "name": tgt, "desktop_only": True}],
                intent_type="desktop_app_launch",
            )

    # Direct typing/writing ("type bee", "type hello world", "write hello world")
    m_type = re.fullmatch(r"(?:type|write)\s+(.+)", norm_clean, re.I)
    if m_type and not re.search(r"\b(?:email|mail|letter|essay|code|script|program)\b", m_type.group(1), re.I):
        payload = m_type.group(1).strip().strip("\"'")
        # Strip Whisper's automatic trailing period on short dictated words/phrases ("Type bee." -> "bee")
        if payload.endswith(".") and not payload.endswith("..") and len(payload.split()) <= 6:
            payload = payload[:-1].strip()
        if payload:
            return RouteResult(kind="instant", actions=[{"do": "type", "text": payload}])

    # Generic music / song playback ("play a song", "play music", "open and play a song")
    if re.fullmatch(r"(?:open\s+and\s+)?(?:play|listen\s+to)\s+(?:a\s+|any\s+|some\s+|me\s+a\s+)?(?:music|songs?|tracks?)(?:\s+(?:on|from|in)\s+youtube(?:\s+music)?)?", low):
        url = resolve_youtube_watch_url("top trending hit song official audio") if resolve_yt_autoplay else "https://music.youtube.com"
        return RouteResult(kind="instant", actions=[{"do": "open", "name": url, "song_query": "trending music", "autoplay_media": True, "reuse_tab": True}])

    # Named song on YouTube ("play <song name> on youtube", "open and play <song name>", "play song <name>")
    m_yt = (
        re.fullmatch(r"(?:open\s+and\s+)?(?:play|listen\s+to)\s+(?:the\s+|a\s+|an\s+|some\s+)?(?:song\s+|video\s+)?(.+?)\s+(?:on|from|in)\s+youtube(?:\s+music)?", low)
        or re.fullmatch(r"play\s+youtube\s+(?:the\s+|a\s+)?(.+)", low)
    )
    if m_yt:
        q = m_yt.group(1).strip()
        url = resolve_youtube_watch_url(q) if resolve_yt_autoplay else f"https://www.youtube.com/results?search_query={quote_plus(q)}"
        return RouteResult(kind="instant", actions=[{"do": "open", "name": url, "song_query": q, "autoplay_media": True, "reuse_tab": True}])

    m_sp = (
        re.fullmatch(r"(?:open\s+and\s+)?(?:play|listen\s+to)\s+(?:the\s+|a\s+|an\s+|some\s+)?(?:song\s+|video\s+)?(.+?)\s+(?:on|from|in)\s+spotify", low)
        or re.fullmatch(r"play\s+spotify\s+(?:the\s+|a\s+)?(.+)", low)
    )
    if m_sp:
        q = m_sp.group(1).strip()
        return RouteResult(kind="instant", actions=[{"do": "open", "name": f"https://open.spotify.com/search/{quote(q)}", "autoplay_media": True, "reuse_tab": True}])

    m_play = re.fullmatch(r"(?:open\s+and\s+)?(?:play|listen\s+to)\s+(?:the\s+|a\s+|an\s+|some\s+)?(?:song\s+|video\s+)?(.+)", low)
    if m_play:
        q = m_play.group(1).strip()
        if 1 <= len(q.split()) <= 14:
            url = resolve_youtube_watch_url(q) if resolve_yt_autoplay else f"https://www.youtube.com/results?search_query={quote_plus(q)}"
            return RouteResult(kind="instant", actions=[{"do": "open", "name": url, "song_query": q, "autoplay_media": True, "reuse_tab": True}])

    # YouTube search inside the existing YouTube tab ("search youtube for X", "search for X on youtube")
    m_yt_search = (
        re.fullmatch(r"search\s+(?:on\s+|in\s+)?youtube\s+(?:for\s+)?(.+)", low)
        or re.fullmatch(r"search\s+(?:for\s+)?(.+?)\s+(?:on|in)\s+youtube", low)
    )
    if m_yt_search:
        q = m_yt_search.group(1).strip()
        if q:
            return RouteResult(kind="instant", actions=[{"do": "open", "name": f"https://www.youtube.com/results?search_query={quote_plus(q)}", "reuse_tab": True}])

    # Google search
    m_search = re.fullmatch(r"(?:search(?:\s+(?:on\s+)?google)?\s+(?:for\s+)?|google\s+)(.+)", low)
    if m_search:
        q = m_search.group(1).strip()
        if q:
            return RouteResult(kind="instant", actions=[{"do": "open", "name": f"https://www.google.com/search?q={quote_plus(q)}", "reuse_tab": True}])

    # Studio artwork generation ("draw Shin-chan", "create a 3D sphere", "generate a beautiful landscape image")
    m_art = re.match(r"^(?:draw|paint|generate|create|make|render|illustrate|sketch)\s+(?:me\s+)?(?:an?\s+)?(.+)$", norm, re.I)
    if m_art and not re.search(
        r"\b(?:email|mail|tab|folder|file|script|code|note|reminder|task|meeting|"
        r"presentation|powerpoint|ppt|pptx|slides?|deck|excel|spreadsheet|workbook|dashboard|xlsx|expense|budget|pivot|"
        r"word|document|report|letter|resume|essay|assignment|docx|pdf)\b",
        m_art.group(1),
        re.I,
    ):
        return RouteResult(kind="art", subject=m_art.group(1).strip(" .!?"), intent_type="image_generation")

    # Dedicated Research task route ("research electric vehicles")
    m_res = re.match(r"^research\s+(.+)$", norm, re.I)
    if m_res:
        return RouteResult(kind="chat", subject=norm, intent_type="research_task")

    # Conversational Q&A / general chat (no unnecessary screenshots unless UI/desktop action is requested)
    if _CHAT_START_RE.match(low) and not _SCREEN_REF_RE.search(low):
        return RouteResult(kind="chat", subject=norm)
    if not _SCREEN_REF_RE.search(low) and not re.search(
        r"\b(?:click|double\s+click|right\s+click|tap|press|hit|type|write|scroll|drag|open|launch|"
        r"close|minimize|maximize|switch|focus|select|copy|paste|save|delete|remove|rename|move|"
        r"button|link|icon|menu|field|box|tab|window|file|folder|app|browser|chrome|edge|paint|notepad)\b",
        low,
    ):
        return RouteResult(kind="chat", subject=norm)

    return RouteResult(kind="planner")
