"""Native Win32 Global Hotkey Manager (`RegisterHotKey`) for Chief.

Supports system-wide hotkeys from any foreground application:
- Summon / Toggle Companion HUD: `Ctrl + Shift + Space`
- Push-to-Talk Voice Command:    `Ctrl + Alt + Space`
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import os
import threading
from typing import Callable

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000

VK_SPACE = 0x20
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

HOTKEY_ID_SUMMON = 0xC1EF
HOTKEY_ID_PTT = 0xC1F0


class GlobalHotkeyManager:
    """Register and pump global Win32 hotkeys on a dedicated background thread."""

    def __init__(
        self,
        *,
        on_summon: Callable[[], None] | None = None,
        on_ptt: Callable[[], None] | None = None,
    ) -> None:
        self.on_summon = on_summon
        self.on_ptt = on_ptt
        self._thread_id: int = 0
        self._running = False
        self._ready = threading.Event()
        self.registered_summon = False
        self.registered_ptt = False

    def start(self) -> bool:
        if os.name != "nt" or self._running:
            return False
        self._running = True
        self._ready.clear()

        def _pump() -> None:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            self._thread_id = int(kernel32.GetCurrentThreadId())
            msg = ctypes.wintypes.MSG()
            # Force thread message queue creation before signaling ready.
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)

            self.registered_summon = bool(
                user32.RegisterHotKey(
                    None, HOTKEY_ID_SUMMON, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_SPACE
                )
            )
            self.registered_ptt = bool(
                user32.RegisterHotKey(
                    None, HOTKEY_ID_PTT, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_SPACE
                )
            )
            self._ready.set()

            try:
                while self._running:
                    ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                    if ret <= 0:
                        break
                    if msg.message == WM_HOTKEY:
                        hk_id = int(msg.wParam)
                        if hk_id == HOTKEY_ID_SUMMON and self.on_summon is not None:
                            try:
                                self.on_summon()
                            except Exception:
                                pass
                        elif hk_id == HOTKEY_ID_PTT and self.on_ptt is not None:
                            try:
                                self.on_ptt()
                            except Exception:
                                pass
            finally:
                if self.registered_summon:
                    user32.UnregisterHotKey(None, HOTKEY_ID_SUMMON)
                if self.registered_ptt:
                    user32.UnregisterHotKey(None, HOTKEY_ID_PTT)
                self.registered_summon = False
                self.registered_ptt = False
                self._running = False

        threading.Thread(target=_pump, daemon=True).start()
        self._ready.wait(timeout=1.5)
        return self.registered_summon or self.registered_ptt

    def stop(self) -> None:
        self._running = False
        if os.name == "nt" and self._thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
            self._thread_id = 0
