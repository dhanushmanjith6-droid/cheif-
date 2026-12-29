"""CHIEF 5.0 Indian Accent Adaptation Trainer & Real-Time Windows Speaker Output Monitor.

1. `WindowsSpeakerActivityMonitor`:
   Reads the live Windows Core Audio render endpoint peak (`IAudioMeterInformation::GetPeakValue`,
   `0.0..1.0`) in <0.1ms so CHIEF knows whenever YouTube, Spotify, movies, or CHIEF's own TTS are
   playing through the laptop speakers — preventing speaker output from triggering false commands.

2. `IndianAccentProfile`:
   Persistent personal Indian-English / Hinglish / Tollywood / Bollywood accent adaptation store
   (`~/.chief/indian_accent_profile.json`) combining:
   - Built-in phonetic corrections for common Whisper Indian-accent confusions observed on real audio
     (e.g., `xalima -> Zaalima`, `isque hue -> Ishq Hai`, `play the next cycle -> play the next song`,
     `exist all the patterns -> exit all tabs`, `next tap -> next tab`, `power point -> PowerPoint`).
   - Interactive calibration training (`learn_from_calibration(target, heard)`) that records spoken
     phrases in RAM (zero disk audio!), automatically extracts word/bigram phonetic overrides from
     your own voice, and improves local + cloud command recognition immediately.
"""

from __future__ import annotations

import ctypes
import difflib
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from .storage import DATA_DIR, redact_secrets

CALIBRATION_PROMPTS: tuple[dict[str, str], ...] = (
    {"id": "wake_music", "text": "Hey Chief, play Zaalima song on YouTube"},
    {"id": "wake_telugu", "text": "Hey Chief, play Naatu Naatu Telugu song"},
    {"id": "wake_ppt", "text": "Hey Chief, open PowerPoint and create a presentation about AI"},
    {"id": "wake_media", "text": "Hey Chief, play the next song and increase volume"},
    {"id": "wake_screen", "text": "Hey Chief, explain what is on my screen"},
)

# High-precision built-in Indian-English / Hinglish / Bollywood / Tollywood Whisper phonetic fixes
BUILTIN_INDIAN_ACCENT_RULES: tuple[tuple[str, str], ...] = (
    # Real observed Bollywood / Tollywood / Indian music mishearings
    (r"\bxalima\b", "Zaalima"),
    (r"\bzalima\b", "Zaalima"),
    (r"\bsalima\s+song\b", "Zaalima song"),
    (r"\bisque\s+hue\b", "Ishq Hai"),
    (r"\bishq\s+hue\b", "Ishq Hai"),
    (r"\bisk\s+hai\b", "Ishq Hai"),
    (r"\b(?:natu|nattu)\s+(?:natu|nattu)\b", "Naatu Naatu"),
    (r"\bbutta\s+boma\b", "Butta Bomma"),
    (r"\bkesaria\b", "Kesariya"),
    (r"\barijith\b", "Arijit"),
    (r"\banirud\b", "Anirudh"),
    (r"\b(?:telgu|telegu|telugo)\b", "Telugu"),
    (r"\bbolywood\b", "Bollywood"),
    (r"\btolywood\b", "Tollywood"),
    # Real observed Indian-English desktop/media command mishearings
    (r"\bplay\s+(?:the\s+)?next\s+cycle\b", "play the next song"),
    (r"\bnext\s+cycle\b", "next song"),
    (r"\bexist\s+all\s+(?:the\s+)?patterns?\b", "close all tabs"),
    (r"\bclose\s+(?:the\s+)?tap\b", "close tab"),
    (r"\bnext\s+tap\b", "next tab"),
    (r"\bnew\s+tap\b", "new tab"),
    (r"\bpower\s+point\b", "PowerPoint"),
    (r"\b(?:excell|axle)\s+(?:sheet|workbook|dashboard|file)\b", "Excel sheet"),
    (r"\bopen\s+(?:excell|axle)\b", "open Excel"),
    (r"\b(?:wall\s*um|valium)\s+(up|down|to)\b", r"volume \1"),
    (r"\bbright\s+ness\b", "brightness"),
    (r"\b(?:spot\s+if\s+i|spotty\s+fly|spotifi)\b", "Spotify"),
    (r"\b(?:what'?s\s*up|what\s+up|watch\s+app|watsapp|whats\s+app)\b", "WhatsApp"),
    (r"\bfile\s+explora\b", "File Explorer"),
    (r"\bscreen\s+short\b", "screenshot"),
    (r"\b(?:g\s*mail|jee\s*mail)\b", "Gmail"),
    (r"\b(?:crome|krome)\b", "Chrome"),
)

INDIAN_WHISPER_INITIAL_PROMPT = (
    "Indian English voice command with Hindi and Telugu song or app names: "
    "Hey Chief, play Zaalima, Ishq Hai, Kesariya, Naatu Naatu, Telugu song, "
    "open PowerPoint, Excel, Word, Chrome, WhatsApp, Spotify, YouTube, next song, pause, volume, brightness."
)


class IndianAccentProfile:
    """Persistent personal Indian-accent adaptation lexicon and calibration history."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else (DATA_DIR / "indian_accent_profile.json")
        self._lock = threading.Lock()
        self._data = self._load()

    def _load(self) -> dict[str, Any]:
        base: dict[str, Any] = {
            "enabled": True,
            "accent_region": "en-IN",
            "custom_corrections": {},  # lower_heard -> intended
            "calibrations": [],  # recent calibration summaries (no raw audio ever stored!)
            "recommended_rms_floor": 0.0,
            "updated_ts": 0.0,
        }
        if self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    base.update(raw)
                    if not isinstance(base.get("custom_corrections"), dict):
                        base["custom_corrections"] = {}
                    if not isinstance(base.get("calibrations"), list):
                        base["calibrations"] = []
            except Exception:
                pass
        return base

    def _save_locked(self) -> None:
        self._data["updated_ts"] = time.time()
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass

    def apply_corrections(self, text: str) -> str:
        """Apply learned personal accent overrides + built-in Indian-English phonetic corrections."""
        s = str(text or "").strip()
        if not s:
            return ""
        with self._lock:
            enabled = bool(self._data.get("enabled", True))
            custom = dict(self._data.get("custom_corrections") or {})
        if not enabled:
            return s

        # 1) Apply user's personally trained accent corrections first (longest phrases first)
        for heard, intended in sorted(custom.items(), key=lambda kv: len(kv[0]), reverse=True):
            h = str(heard or "").strip()
            t = str(intended or "").strip()
            if len(h) >= 2 and t:
                s = re.sub(rf"\b{re.escape(h)}\b", t, s, flags=re.I)

        # 2) Apply built-in Indian-English / Hinglish / Tollywood phonetic normalizations
        for pat, repl in BUILTIN_INDIAN_ACCENT_RULES:
            s = re.sub(pat, repl, s, flags=re.I)
        return re.sub(r"\s+", " ", s).strip()

    def add_correction(self, heard: str, intended: str) -> dict[str, Any]:
        h = " ".join(re.sub(r"[^\w\s'-]", " ", str(heard or "").lower()).split())
        t = " ".join(str(intended or "").strip().split())
        if len(h) < 2 or not t or h == t.lower():
            return {"ok": False, "error": "Provide distinct heard and intended words/phrases."}
        with self._lock:
            self._data.setdefault("custom_corrections", {})[h] = t
            self._save_locked()
        return {"ok": True, "heard": h, "intended": t, "total_custom": len(self._data["custom_corrections"])}

    def remove_correction(self, heard: str) -> bool:
        h = " ".join(re.sub(r"[^\w\s'-]", " ", str(heard or "").lower()).split())
        with self._lock:
            removed = self._data.setdefault("custom_corrections", {}).pop(h, None) is not None
            if removed:
                self._save_locked()
            return removed

    def learn_from_calibration(self, target_phrase: str, raw_heard: str, *, peak_rms: float = 0.0) -> dict[str, Any]:
        """Align what local STT heard against `target_phrase` and auto-learn personal phonetic mappings."""
        tgt_clean = " ".join(str(target_phrase or "").strip().split())
        hrd_clean = " ".join(str(raw_heard or "").strip().split())
        tgt_words = [re.sub(r"[^\w'-]", "", w) for w in tgt_clean.split() if re.sub(r"[^\w'-]", "", w)]
        hrd_words = [re.sub(r"[^\w'-]", "", w) for w in hrd_clean.split() if re.sub(r"[^\w'-]", "", w)]

        t_low = [w.lower() for w in tgt_words]
        h_low = [w.lower() for w in hrd_words]
        sm = difflib.SequenceMatcher(None, h_low, t_low)
        learned: dict[str, str] = {}
        stop_words = {"the", "a", "an", "and", "or", "to", "in", "on", "of", "for", "is", "my", "hey", "chief"}

        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "replace" and 1 <= (i2 - i1) <= 3 and 1 <= (j2 - j1) <= 3:
                h_seg = " ".join(h_low[i1:i2]).strip()
                t_seg = " ".join(tgt_words[j1:j2]).strip()
                if len(h_seg) >= 3 and h_seg != t_seg.lower() and h_seg not in stop_words:
                    learned[h_seg] = t_seg

        sim_score = round(difflib.SequenceMatcher(None, " ".join(h_low), " ".join(t_low)).ratio(), 3)
        with self._lock:
            custom = self._data.setdefault("custom_corrections", {})
            for k, v in learned.items():
                custom[k] = v
            if peak_rms > 0:
                prev = float(self._data.get("recommended_rms_floor") or 0.0)
                est = max(45.0, min(180.0, peak_rms * 0.14))
                self._data["recommended_rms_floor"] = round(est if prev <= 0 else (prev * 0.6 + est * 0.4), 1)
            cals = self._data.setdefault("calibrations", [])
            cals.append(
                {
                    "ts": time.time(),
                    "target": tgt_clean,
                    "heard": hrd_clean,
                    "similarity": sim_score,
                    "learned": learned,
                }
            )
            del cals[:-25]
            self._save_locked()
        return {
            "ok": True,
            "target": tgt_clean,
            "heard": hrd_clean,
            "similarity": sim_score,
            "learned": learned,
            "total_custom_rules": len(self._data["custom_corrections"]),
        }

    def whisper_prompt_hint(self) -> str:
        with self._lock:
            custom_vals = list((self._data.get("custom_corrections") or {}).values())[:18]
        extra = (", " + ", ".join(dict.fromkeys(custom_vals))) if custom_vals else ""
        return (INDIAN_WHISPER_INITIAL_PROMPT + extra)[:460]

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "enabled": bool(self._data.get("enabled", True)),
                "accent_region": str(self._data.get("accent_region") or "en-IN"),
                "builtin_rules_count": len(BUILTIN_INDIAN_ACCENT_RULES),
                "custom_corrections": dict(self._data.get("custom_corrections") or {}),
                "calibration_count": len(self._data.get("calibrations") or []),
                "recent_calibrations": list((self._data.get("calibrations") or [])[-5:]),
                "calibration_prompts": list(CALIBRATION_PROMPTS),
                "recommended_rms_floor": float(self._data.get("recommended_rms_floor") or 0.0),
            }


_DEFAULT_ACCENT_PROFILE: IndianAccentProfile | None = None


def get_default_accent_profile() -> IndianAccentProfile:
    global _DEFAULT_ACCENT_PROFILE
    if _DEFAULT_ACCENT_PROFILE is None:
        _DEFAULT_ACCENT_PROFILE = IndianAccentProfile()
    return _DEFAULT_ACCENT_PROFILE


# ---------------------------------------------------------------------------
# Real-Time Windows Speaker Output Peak Monitor (Core Audio IAudioMeterInformation)
# ---------------------------------------------------------------------------
class WindowsSpeakerActivityMonitor:
    """Thread-local Windows WASAPI speaker peak reader (`0.0..1.0`) to reject speaker/YouTube output."""

    def __init__(self, *, active_threshold: float = 0.025, tail_s: float = 1.15) -> None:
        self.active_threshold = max(0.005, float(active_threshold))
        self.tail_s = max(0.2, float(tail_s))
        self._tls = threading.local()
        self.last_peak: float = 0.0
        self.last_active_ts: float = -100.0
        self.rejected_speaker_frames: int = 0

    def _get_meter(self) -> Any:
        if os.name != "nt":
            return None
        if getattr(self._tls, "init_done", False):
            return getattr(self._tls, "meter", None)
        self._tls.init_done = True
        self._tls.meter = None
        try:
            import comtypes
            from ctypes import POINTER, c_float, c_uint, c_void_p, byref
            from comtypes import COMMETHOD, GUID, HRESULT, IUnknown

            try:
                comtypes.CoInitialize()
            except Exception:
                pass

            class _IMMDevice(IUnknown):
                _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
                _methods_ = [
                    COMMETHOD(
                        [],
                        HRESULT,
                        "Activate",
                        (["in"], POINTER(GUID), "iid"),
                        (["in"], ctypes.c_ulong, "dwClsCtx"),
                        (["in"], c_void_p, "pActivationParams"),
                        (["out"], POINTER(c_void_p), "ppInterface"),
                    )
                ]

            class _IMMDeviceEnumerator(IUnknown):
                _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
                _methods_ = [
                    COMMETHOD([], HRESULT, "EnumAudioEndpoints", (["in"], c_uint, "dataFlow"), (["in"], ctypes.c_ulong, "dwStateMask"), (["out"], POINTER(c_void_p), "ppDevices")),
                    COMMETHOD([], HRESULT, "GetDefaultAudioEndpoint", (["in"], c_uint, "dataFlow"), (["in"], c_uint, "role"), (["out"], POINTER(POINTER(_IMMDevice)), "ppEndpoint")),
                ]

            class _IAudioMeterInformation(IUnknown):
                _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
                _methods_ = [COMMETHOD([], HRESULT, "GetPeakValue", (["out"], POINTER(c_float), "pfPeak"))]

            enum = comtypes.CoCreateInstance(
                GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"),
                _IMMDeviceEnumerator,
                comtypes.CLSCTX_ALL,
            )
            dev = enum.GetDefaultAudioEndpoint(0, 1)  # eRender, eMultimedia
            ptr = dev.Activate(byref(_IAudioMeterInformation._iid_), comtypes.CLSCTX_ALL, None)
            self._tls.meter = ctypes.cast(ptr, POINTER(_IAudioMeterInformation))
        except Exception:
            self._tls.meter = None
        return self._tls.meter

    def read_peak(self, *, now: float | None = None) -> float:
        ts = time.monotonic() if now is None else float(now)
        meter = self._get_meter()
        if meter is None:
            return 0.0
        try:
            peak = float(meter.GetPeakValue())
        except Exception:
            self._tls.init_done = False
            self._tls.meter = None
            return 0.0
        self.last_peak = max(0.0, min(1.0, peak))
        if self.last_peak >= self.active_threshold:
            self.last_active_ts = ts
        return self.last_peak

    def is_speaker_playing(self, *, now: float | None = None) -> tuple[bool, float]:
        ts = time.monotonic() if now is None else float(now)
        peak = self.read_peak(now=ts)
        active = (peak >= self.active_threshold) or ((ts - self.last_active_ts) < self.tail_s)
        return active, peak
