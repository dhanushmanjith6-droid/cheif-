# Chief v3.1 — Hands-Free Windows AI Companion (3D Crimson Neural Orb + Holographic HUD)

A fast, local-first Windows AI desktop companion featuring a **Floating 3D Crimson Neural Orb**, **Holographic Crimson HUD**, **True Hands-Free Voice Control**, **instant Volume / Brightness / Mute / Mail / Song Autoplay**, **zero-lag Start Menu + Store App Launching**, **multi-command chaining**, **Paint 2D & Paint 3D**, **Adobe Express / Firefly & 16:9 Anime Studio**, **Screen Explain**, **Safety Guards**, **MCP Server**, and **WebSocket Brain**.

## Quick Start (1 Word)
- **Launch Chief (Floating 3D Crimson Orb + Holographic HUD + System Tray):**
  Press **`Win + R`**, type **`chief`**, and press **Enter** — or double-click `start_chief.vbs`.
- **Start Orb & Tray quietly (no HUD popup):** `chief gui --tray-only`
- **Classic Tkinter Crimson HUD fallback:** `chief gui --tk`
- **Direct CLI commands:** `chief open whatsapp`, `chief open paint 3d and draw a 3d cube`, `chief what's the weather`
- **Interactive Terminal Voice:** `chief voice`
- **Readiness Doctor:** `chief doctor`

## What's New in Chief v3.0 (Ultron Architecture)
- **Ultron Crimson Holographic HUD (`chief/hud_html.py`, `chief/desktop.py`):** Obsidian-crimson (`#070203`) radial interface, 56px `#ff2a1f` grid, glowing `C·H·I·E·F` header, 60 FPS 2D-canvas **3D Neural Sphere** inside 6 counter-rotating SVG rings, 7 accent swatches, live PC telemetry, Activity Log & Settings drawers, and inline Art Studio previews — launched as a frameless native app window via Microsoft Edge `--app` (zero Node/Vite required).
- **Floating Transparent 3D Neural Orb (`ChiefOrbWidget`) + System Tray (`pystray`):** Churning 3D red neural mesh with firing synapses and glowing `C·H·I·E·F` label floating transparently on desktop. Click to open HUD, drag anywhere, right-click for quick menu, or press `Ctrl+Alt+U` to show/hide.
- **Ultron Continuous Single-Stream Listening (`chief/voice.py` + `chief/mic_level.ps1`):**
  - Automatically unmutes and sets Windows capture microphone level to 100% at boot.
  - Keeps one continuous `sounddevice.InputStream` open on the best physical mic (skipping Virtual / Stereo Mix).
  - Auto-gain boost (`normalize_audio_gain`) + `0.25s` tail pad so soft laptop mics never clip `"WhatsApp"`, `"Paint 3D"`, or `"Chief"`.
  - Hard speaker-echo drop while speaking (`ECHO_TAIL = 0.85s`), **8-second follow-up window**, **Always-Direct** or **`"Chief"` Wake** mode, and instant spoken stop (`stop / wait / enough / quiet / cancel / ruko / bas / chup`).
- **Pipelined Voice Synthesis (`ChiefTTS`):** Sentence-by-sentence neural speech supporting **Indian Neural Voices** (`Prabhat`, `Neerja Expressive`, Hindi, Telugu) AND pure-NumPy **Ultron Deep Metallic (Christopher)** DSP voice, pulsing the HUD sphere in real time.
- **Sub-Second Local PC & Conversational Commands (`chief/pc_tools.py`, `chief/router.py`, `chief/executor.py`):**
  - Instant time, date, battery, CPU/RAM/disk telemetry, live Open-Meteo weather (cached), Start Menu `.lnk` launcher for any installed app, safe `close <app>` with spoken `"yes"` / `"cancel"` confirmation, persistent reminders (spoken aloud when due + tray toast), local memory (`"remember ..."`), and streaming conversational Gemini Q&A.

## Hotkeys
| Shortcut | Action |
|---|---|
| `Ctrl + Alt + U` | Show / hide Floating 3D Neural Orb |
| `Ctrl + Shift + Space` | Open / focus Holographic Chief HUD |
| `Ctrl + Alt + Space` | Toggle listening / interrupt Chief |
| `Space` (in HUD) | Toggle listening / interrupt Chief |
| `Esc` twice (`2×Esc`) | Emergency stop & release all inputs |
