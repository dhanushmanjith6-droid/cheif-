"""Chief v3.0 Ultron-Style Crimson Holographic HUD (Self-Contained HTML5 + 60 FPS 3D Neural Sphere).

Faithfully reproduces the visual aesthetic and interaction model of thiruking/ultron-voice:
- Obsidian-crimson (#070203) radial void + 56px sci-fi grid + corner-bracket glassmorphic panels
- Spaced glowing `C·H·I·E·F` monospace header, live clock, Activity Log drawer, Settings drawer
- 7 Ultron accent color swatches (defaulting to Ultron Red `#ff2a1f`)
- Center 60 FPS 2D Canvas 3D Neural Sphere (makeMesh / fire / drawSphere) inside 6 counter-rotating glowing SVG rings
- Left panel: Live Transcript, Quick Command Chips, and Inline Art Studio Preview (Paint / Paint 3D / Adobe / Improve)
- Right panel: System Telemetry (Brain, Model, Mode, First Word, Ears, Voice, CPU, RAM, Battery, Disk, Top Apps, Reminders)
- Bottom glassmorphic Voice/Text command bar with instant Stop & live EventSource sync
"""

from __future__ import annotations

HUD_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Chief</title>
<style>
:root{
  --acc:#79bfed;
  --acc2:#7c87dc;
  --bg:#0f1d36;
  --panel:linear-gradient(145deg,rgba(22,46,84,.62),rgba(44,42,92,.48));
  --line:rgba(121,191,237,.34);
  --text:#eef6ff;
  --muted:#9eb7d8;
  /* Legacy accent presets preserved: cyan #22d3ee, Ultron Red #ff2a1f */
}
*{box-sizing:border-box}
html,body{margin:0;padding:0;width:100%;height:100%;overflow:hidden;background:#070e1d;color:var(--text)}
.jv{
  position:fixed;inset:0;display:flex;flex-direction:column;overflow:hidden;color:var(--text);
  background:
    radial-gradient(ellipse at 22% 18%,rgba(121,191,237,.22) 0%,transparent 48%),
    radial-gradient(ellipse at 82% 82%,rgba(124,135,220,.24) 0%,transparent 50%),
    radial-gradient(ellipse at 52% 52%,rgba(32,74,130,.36) 0%,var(--bg) 58%,#070e1d 100%);
  font:15px/1.5 "Segoe UI Variable","Segoe UI",system-ui,sans-serif;
  -webkit-font-smoothing:antialiased;
}
.jv-grid{
  position:absolute;inset:0;pointer-events:none;
  background-image:
    radial-gradient(rgba(224,242,255,.55) 1px,transparent 1px),
    radial-gradient(rgba(121,191,237,.32) 1px,transparent 1px),
    linear-gradient(color-mix(in srgb,var(--acc) 6%,transparent) 1px,transparent 1px),
    linear-gradient(90deg,color-mix(in srgb,var(--acc) 6%,transparent) 1px,transparent 1px);
  background-size:140px 140px,86px 86px,56px 56px,56px 56px;
  background-position:12px 24px,48px 18px,0 0,0 0;
  opacity:.72;
}
.jv-top{
  position:relative;display:flex;justify-content:space-between;align-items:center;
  margin:12px 24px 6px;padding:10px 20px;border-radius:18px;
  border:1px solid rgba(121,191,237,.38);
  background:linear-gradient(125deg,rgba(20,42,78,.72) 0%,rgba(16,32,62,.62) 55%,rgba(54,48,108,.62) 100%);
  backdrop-filter:blur(18px) saturate(145%);-webkit-backdrop-filter:blur(18px) saturate(145%);
  box-shadow:inset 0 1px 0 rgba(224,242,255,.22),0 10px 28px rgba(4,12,28,.45);
}
.jv-brand-wrap{display:flex;align-items:center;gap:12px}
.jv-selen-mark{filter:drop-shadow(0 0 10px rgba(121,191,237,.7))}
.jv-brand{
  font:600 21px/1 "Cascadia Mono",Consolas,ui-monospace,monospace;
  letter-spacing:.44em;color:var(--acc);
  text-shadow:0 0 16px color-mix(in srgb,var(--acc) 65%,transparent);
}
.jv-sub{
  margin-top:6px;font:11px/1 "Cascadia Mono",Consolas,monospace;
  letter-spacing:.2em;text-transform:uppercase;color:var(--muted);
}
.jv-top-right{display:flex;align-items:center;gap:10px}
.jv-clock{display:flex;flex-direction:column;align-items:flex-end;margin-right:8px;font-family:"Cascadia Mono",Consolas,monospace}
.jv-clock span{font-size:21px;letter-spacing:.06em}
.jv-clock small{font-size:11px;color:var(--muted);text-transform:uppercase;letter-spacing:.15em}
.jv-icon{
  display:grid;place-items:center;width:42px;height:42px;
  border:1px solid var(--line);border-radius:10px;background:rgba(16,4,5,.45);
  color:var(--text);cursor:pointer;transition:background .2s,border-color .2s,box-shadow .2s;
}
.jv-icon:hover:not(:disabled){
  background:color-mix(in srgb,var(--acc) 16%,transparent);
  border-color:var(--acc);
  box-shadow:0 0 12px color-mix(in srgb,var(--acc) 35%,transparent);
}
.jv-icon:disabled{opacity:.38;cursor:default}
.jv-icon.danger{border-color:rgba(255,65,54,.55);color:#ff867c}
.jv-icon.danger:hover{background:rgba(255,42,31,.28);border-color:#ff2a1f;color:#fff}

.jv-stage{
  position:relative;flex:1;min-height:0;
  display:grid;grid-template-columns:minmax(270px,1.05fr) auto minmax(260px,1fr);
  gap:22px;align-items:center;padding:0 24px;
}
.jv-panel{
  align-self:stretch;margin:8px 0;display:flex;flex-direction:column;min-height:0;
  padding:15px 17px;border:1px solid var(--line);border-radius:14px;
  background:var(--panel);backdrop-filter:blur(8px);-webkit-backdrop-filter:blur(8px);
  position:relative;
}
.jv-panel::before,.jv-panel::after{content:"";position:absolute;width:14px;height:14px;border-color:var(--acc);border-style:solid;pointer-events:none}
.jv-panel::before{top:-1px;left:-1px;border-width:2px 0 0 2px;border-top-left-radius:14px}
.jv-panel::after{bottom:-1px;right:-1px;border-width:0 2px 2px 0;border-bottom-right-radius:14px}
.jv-panel h2{
  margin:0 0 10px;font:600 11px/1 "Cascadia Mono",Consolas,monospace;
  letter-spacing:.3em;text-transform:uppercase;color:var(--acc);
  display:flex;justify-content:space-between;align-items:center;
}
.jv-chips{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px}
.jv-chip{
  border:1px solid var(--line);background:rgba(255,255,255,.03);color:var(--text);
  border-radius:999px;padding:4px 10px;font:600 11px/1.2 "Segoe UI",sans-serif;
  cursor:pointer;transition:all .18s;
}
.jv-chip:hover{border-color:var(--acc);background:color-mix(in srgb,var(--acc) 18%,transparent);color:#fff}

.jv-log{max-height:calc(100vh - 178px)}
.jv-log-body{
  flex:1;overflow-y:auto;display:flex;flex-direction:column;gap:10px;
  padding-right:6px;scrollbar-width:thin;scrollbar-color:var(--line) transparent;
}
.jv-line{margin:0;font-size:14px;line-height:1.5;white-space:pre-wrap;word-break:break-word}
.jv-line b{
  display:block;font:600 10px/1.6 "Cascadia Mono",Consolas,monospace;
  letter-spacing:.2em;text-transform:uppercase;color:var(--muted);
}
.jv-chief b{color:var(--acc)}
.jv-system{color:#ffb4a8;font-size:12.5px}
.jv-hint{margin:0;color:var(--muted);font-size:13px}

.jv-art-box{
  margin-top:10px;padding-top:10px;border-top:1px solid var(--line);
  display:none;flex-direction:column;gap:8px;
}
.jv-art-box.show{display:flex}
.jv-art-box img{
  width:100%;max-height:165px;object-fit:contain;border-radius:8px;
  border:1px solid var(--line);background:#090304;
}
.jv-art-actions{display:flex;flex-wrap:wrap;gap:6px}

.jv-core-wrap{display:flex;flex-direction:column;align-items:center;gap:12px}
.jv-core{
  position:relative;width:min(52vh,42vw,470px);aspect-ratio:1;
  padding:0;border:0;border-radius:50%;background:none;cursor:pointer;
}
.jv-rings{
  position:absolute;inset:0;width:100%;height:100%;fill:none;stroke:var(--acc);
  overflow:visible;filter:drop-shadow(0 0 6px color-mix(in srgb,var(--acc) 55%,transparent));
  transition:opacity .4s;opacity:.26;
}
.jv-idle .jv-rings{opacity:.14}
.jv-paused .jv-rings{opacity:.09}
.jv-rings g{transform-origin:200px 200px;will-change:transform}
.jv-canvas{position:absolute;inset:0;width:100%;height:100%}
.r1{animation:jv-rot 120s linear infinite}
.r2{animation:jv-rot 40s linear infinite reverse}
.r3{animation:jv-rot 70s linear infinite}
.r4{animation:jv-rot 22s linear infinite reverse}
.r5{animation:jv-rot 30s linear infinite}
.jv-spin{opacity:0;transition:opacity .3s}
.jv-thinking .jv-spin{opacity:1;animation:jv-rot 1.1s linear infinite}
.jv-thinking .r2,.jv-thinking .r4{animation-duration:6s}
.jv-status{
  display:flex;align-items:center;gap:10px;
  font:600 13px/1 "Cascadia Mono",Consolas,monospace;
  letter-spacing:.34em;text-transform:uppercase;color:var(--acc);
}
.jv-dot{width:8px;height:8px;border-radius:50%;background:var(--acc);box-shadow:0 0 10px var(--acc)}
.jv-hearing .jv-dot,.jv-follow .jv-dot,.jv-speaking .jv-dot{animation:jv-blink 1.1s ease-in-out infinite}
.jv-live{
  min-height:1.6em;max-width:min(520px,76vw);margin:0;text-align:center;
  font-size:16px;color:var(--text);opacity:.92;
}

.jv-sys{align-self:stretch;max-height:calc(100vh - 178px);overflow-y:auto;scrollbar-width:thin;scrollbar-color:var(--line) transparent}
.jv-sub-h{margin-top:16px!important}
.jv-sys dl{display:grid;grid-template-columns:auto 1fr;gap:8px 12px;margin:0;font-size:13.5px}
.jv-sys dt{color:var(--muted);font:11px/1.6 "Cascadia Mono",Consolas,monospace;letter-spacing:.12em;text-transform:uppercase}
.jv-sys dd{margin:0;text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.jv-rem-list{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:6px;font-size:12.5px}
.jv-rem-list li{display:flex;justify-content:space-between;gap:8px;padding:5px 8px;border:1px solid var(--line);border-radius:8px;background:rgba(255,255,255,.02)}
.jv-rem-list span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.jv-rem-list time{color:var(--acc);font:600 11px/1.4 "Cascadia Mono",Consolas,monospace;white-space:nowrap}

.jv-timeline{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:6px;font-size:12.5px}
.jv-timeline li{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:6px 8px;border:1px solid var(--line);border-radius:8px;background:rgba(255,255,255,.025)}
.jv-badge-st{font:600 10px/1.3 "Cascadia Mono",Consolas,monospace;text-transform:uppercase;padding:2px 6px;border-radius:5px;border:1px solid var(--line);color:var(--acc)}
.jv-ctrl-row{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.jv-approval{
  display:none;flex-direction:column;gap:8px;margin-top:10px;padding:11px 13px;
  border:1px solid #ffc247;border-radius:11px;background:rgba(38,22,4,.86);
  box-shadow:0 0 16px rgba(255,194,71,.22);font-size:12.5px;
}
.jv-approval.show{display:flex}
.jv-approval-title{font:600 11px/1.2 "Cascadia Mono",Consolas,monospace;letter-spacing:.18em;color:#ffc247;text-transform:uppercase}
.jv-screen-ind{
  display:none;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;
  border:1px solid #3dffa8;background:rgba(12,48,28,.62);color:#3dffa8;
  font:600 10px/1 "Cascadia Mono",Consolas,monospace;letter-spacing:.16em;text-transform:uppercase;
}
.jv-screen-ind.on{display:inline-flex}

.jv-bar{
  position:relative;overflow:hidden;display:flex;gap:10px;align-items:center;
  width:min(860px,calc(100% - 32px));margin:6px auto 16px;padding:8px 10px;
  border:1px solid rgba(121,191,237,.40);border-radius:18px;
  background:linear-gradient(125deg,rgba(20,44,82,.68),rgba(46,44,102,.56));
  backdrop-filter:blur(18px) saturate(145%);-webkit-backdrop-filter:blur(18px) saturate(145%);
  box-shadow:inset 0 1px 0 rgba(224,242,255,.2),0 12px 32px rgba(4,12,28,.48);
}
.jv-dock-wave{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;opacity:.55}
.jv-bar>*:not(.jv-dock-wave){position:relative;z-index:1}
.jv-bar:focus-within{border-color:var(--acc);box-shadow:0 0 18px color-mix(in srgb,var(--acc) 22%,transparent)}
.jv-bar input{flex:1;min-width:0;height:42px;padding:0 12px;border:0;background:transparent;color:var(--text);font:15.5px/1 inherit}
.jv-bar input::placeholder{color:var(--muted)}
.jv-bar input:focus{outline:none}
.jv-mic{
  display:grid;place-items:center;width:46px;height:46px;border-radius:12px;
  border:1px solid var(--line);background:transparent;color:var(--muted);cursor:pointer;transition:all .2s;
}
.jv-mic.on{background:var(--acc);color:#140303;border-color:var(--acc);box-shadow:0 0 18px color-mix(in srgb,var(--acc) 62%,transparent)}

.jv-scrim{position:fixed;inset:0;background:rgba(0,0,0,.52);display:none;justify-content:flex-end;z-index:20}
.jv-scrim.open{display:flex;animation:jv-fade .18s ease-out}
.jv-drawer{
  width:min(400px,100%);height:100%;overflow-y:auto;display:flex;flex-direction:column;gap:16px;
  padding:20px 22px;background:#0d0405;border-left:1px solid var(--line);
  animation:jv-slide .22s ease-out;
}
.jv-actions{width:min(520px,100%)}
.jv-drawer-head{display:flex;justify-content:space-between;align-items:center}
.jv-drawer h2{margin:0;font:600 13px/1 "Cascadia Mono",Consolas,monospace;letter-spacing:.3em;text-transform:uppercase;color:var(--acc)}
.jv-drawer label,.jv-drawer fieldset{display:flex;flex-direction:column;gap:7px;margin:0;padding:0;border:0;font-size:13.5px;color:var(--muted)}
.jv-drawer select,.jv-drawer input[type=text]{
  height:42px;padding:0 10px;border:1px solid var(--line);border-radius:10px;
  background:#190809;color:var(--text);font-size:14px;
}
.jv-drawer input[type=range]{accent-color:var(--acc);height:26px}
.jv-check{flex-direction:row!important;align-items:center;gap:11px!important;min-height:38px;color:var(--text)!important;cursor:pointer}
.jv-check input{width:19px;height:19px;accent-color:var(--acc)}
.jv-swatches{display:flex;gap:10px;flex-wrap:wrap}
.jv-swatches button{
  width:38px;height:38px;border-radius:50%;border:2px solid transparent;background:var(--sw);
  cursor:pointer;box-shadow:0 0 12px color-mix(in srgb,var(--sw) 55%,transparent);
}
.jv-swatches button.on{border-color:#fff;transform:scale(1.06)}
.jv-actions ol{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:10px}
.jv-actions li{
  display:flex;flex-direction:column;gap:4px;padding:10px 12px;
  border:1px solid var(--line);border-radius:8px;font-size:13px;line-height:1.45;color:var(--muted);
}
.jv-actions li div{display:flex;justify-content:space-between;gap:8px}
.jv-actions b{color:var(--acc)}
.jv-actions code{font:12px/1.4 "Cascadia Mono",Consolas,monospace;color:var(--text)}

@keyframes jv-rot{to{transform:rotate(360deg)}}
@keyframes jv-blink{50%{opacity:.3}}
@keyframes jv-fade{from{opacity:0}}
@keyframes jv-slide{from{transform:translateX(28px);opacity:0}}
@media (max-width:980px){
  .jv-stage{grid-template-columns:1fr;grid-template-rows:auto 1fr;padding:0 14px;gap:10px}
  .jv-sys{display:none}
  .jv-log{order:2;max-height:30vh}
  .jv-core{width:min(64vw,42vh)}
}
@media (prefers-reduced-motion:reduce){
  .jv-rings g,.jv-spin,.jv-dot,.jv-bar,.jv-panel{animation:none!important;transition:none!important}
}
</style>
</head>
<body>
<div id="root" class="jv jv-idle">
  <div class="jv-grid" aria-hidden="true"></div>

  <header class="jv-top">
    <div class="jv-brand-wrap">
      <svg class="jv-selen-mark" width="30" height="30" viewBox="0 0 32 32" fill="none" aria-hidden="true">
        <defs><linearGradient id="slg" x1="0" y1="0" x2="32" y2="32"><stop offset="0%" stop-color="#e0f4ff"/><stop offset="55%" stop-color="#79bfed"/><stop offset="100%" stop-color="#7c87dc"/></linearGradient></defs>
        <path d="M18.5 5C11.5 5 8 10 14 14.5C20 19 23.5 23 14.5 27C22.5 27 25 21 19 16.5C13 12 10.5 8 18.5 5Z" fill="url(#slg)"/>
        <path d="M12 7C8 10.5 8.5 14 13 17.5C17.5 21 18.5 24 13 26.5" stroke="#eef6ff" stroke-opacity=".65" stroke-width="1.3" stroke-linecap="round"/>
      </svg>
      <div>
        <div class="jv-brand">C·H·I·E·F</div>
        <div class="jv-sub" id="subline">Neural interface · online</div>
      </div>
    </div>
    <div class="jv-top-right">
      <div id="screen-indicator" class="jv-screen-ind" title="Screen observation active (privacy masks enforced)">● Screen Active</div>
      <div class="jv-clock">
        <span id="clk-time">--:--</span>
        <small id="clk-date">---</small>
      </div>
      <button class="jv-icon" id="btn-glass-menu" title="Compact Glass Menu" aria-label="Open Compact Glass Menu" onclick="fetch('/v1/chief/open_menu',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})">◈</button>
      <button class="jv-icon danger" id="btn-stop-top" title="Emergency Stop (2×Esc)" aria-label="Emergency Stop">■</button>
      <button class="jv-icon" id="btn-actions" title="Activity log" aria-label="Open Activity Log">☰</button>
      <button class="jv-icon" id="btn-glass-settings" title="DeepSeek &amp; Glass Settings" aria-label="Open Settings" onclick="fetch('/v1/chief/open_settings',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})">⚙</button>
      <button class="jv-icon" id="btn-settings" title="Quick Drawer" style="display:none">⚙</button>
    </div>
  </header>

  <main class="jv-stage">
    <aside class="jv-panel jv-log" role="region" aria-label="Conversation transcript and quick actions">
      <h2>Transcript <span id="mode-badge" style="color:var(--muted);letter-spacing:.16em">DRIVE</span></h2>
      <div class="jv-chips">
        <button class="jv-chip" data-cmd="explain the content on my screen">Explain</button>
        <button class="jv-chip" data-cmd="research electric cars">Research</button>
        <button class="jv-chip" data-cmd="create a powerpoint presentation">PowerPoint</button>
        <button class="jv-chip" data-cmd="create an excel dashboard">Excel</button>
        <button class="jv-chip" data-cmd="create a word report">Word</button>
        <button class="jv-chip" data-cmd="open paint 3d and draw a 3d cube">3D Paint</button>
        <button class="jv-chip" data-cmd="open whatsapp">WhatsApp</button>
        <button class="jv-chip" data-cmd="open spotify">Spotify</button>
        <button class="jv-chip" data-cmd="compose email">Mail</button>
        <button class="jv-chip" data-cmd="show my calendar">Calendar</button>
        <button class="jv-chip" data-cmd="increase volume">Vol +</button>
        <button class="jv-chip" data-cmd="decrease volume">Vol -</button>
        <button class="jv-chip" data-cmd="increase brightness">Bright +</button>
        <button class="jv-chip" data-cmd="what's the weather">Weather</button>
      </div>
      <div id="log-body" class="jv-log-body" role="log" aria-live="polite" aria-label="Live transcript">
        <p class="jv-hint">Say "Chief" (or speak any command directly), tap the glowing core, or type below.</p>
      </div>
      <div id="art-box" class="jv-art-box">
        <img id="art-img" alt="Chief Art Studio preview" />
        <div class="jv-art-actions">
          <button class="jv-chip" data-art="paint">Paint</button>
          <button class="jv-chip" data-art="paint3d">Paint 3D</button>
          <button class="jv-chip" data-art="adobe">Open in Adobe</button>
          <button class="jv-chip" data-art="improve">Improve</button>
        </div>
      </div>
    </aside>

    <div class="jv-core-wrap">
      <button class="jv-core" id="btn-core" title="Tap or press Space: Toggle mic / Interrupt" aria-label="Toggle microphone or interrupt Chief">
        <svg viewBox="0 0 400 400" class="jv-rings" aria-hidden="true">
          <g class="r1"><circle cx="200" cy="200" r="192" stroke-width="9" stroke-dasharray="1.4 5.3" opacity=".55" /></g>
          <g class="r1"><circle cx="200" cy="200" r="192" stroke-width="16" stroke-dasharray="2.5 98" /></g>
          <g class="r2"><circle cx="200" cy="200" r="172" stroke-width="2.5" stroke-dasharray="290 70" /></g>
          <g class="r3"><circle cx="200" cy="200" r="156" stroke-width="7" stroke-dasharray="38 13" opacity=".3" /></g>
          <g class="r4"><circle cx="200" cy="200" r="140" stroke-width="1.5" stroke-dasharray="210 230" /></g>
          <g class="r5"><circle cx="200" cy="200" r="124" stroke-width="3" stroke-dasharray="60 120" opacity=".8" /></g>
          <circle cx="200" cy="200" r="112" stroke-width="1" opacity=".5" />
          <g class="jv-spin"><circle cx="200" cy="200" r="132" stroke-width="4" stroke-dasharray="90 740" /></g>
        </svg>
        <canvas id="sphere" class="jv-canvas"></canvas>
      </button>
      <div class="jv-status" role="status" aria-live="polite">
        <span class="jv-dot"></span>
        <span id="status-txt">STANDBY</span>
      </div>
      <p class="jv-live" id="live-heard" aria-live="polite"></p>
    </div>

    <aside class="jv-panel jv-sys">
      <h2>System</h2>
      <dl>
        <dt>Brain</dt><dd id="sys-brain">—</dd>
        <dt>Mode</dt><dd id="sys-mode">drive</dd>
        <dt>First word</dt><dd id="sys-first">—</dd>
        <dt>Ears</dt><dd id="sys-ears">Continuous · Local</dd>
        <dt>Voice</dt><dd id="sys-voice">—</dd>
        <dt>CPU / RAM</dt><dd id="sys-cpuram">—</dd>
        <dt>Battery</dt><dd id="sys-bat">—</dd>
        <dt>Disk C:</dt><dd id="sys-disk">—</dd>
      </dl>
      <h2 class="jv-sub-h">Task Timeline <span id="plan-ver" style="color:var(--muted);letter-spacing:.12em">IDLE</span></h2>
      <p id="next-step-hint" class="jv-hint" style="margin-bottom:6px;font-size:12px"></p>
      <ul id="task-timeline" class="jv-timeline"><li class="jv-hint" style="border:0;padding:0">No active multi-step plan.</li></ul>
      <div class="jv-ctrl-row">
        <button type="button" class="jv-chip" id="btn-pause-task">Pause Task</button>
        <button type="button" class="jv-chip" id="btn-clear-overlay">Clear Overlay</button>
      </div>
      <div id="approval-card" class="jv-approval" role="alertdialog" aria-labelledby="apr-title">
        <div class="jv-approval-title" id="apr-title">Approval Required</div>
        <div id="apr-body"></div>
        <div class="jv-ctrl-row">
          <button type="button" class="jv-chip" id="btn-apr-yes" style="border-color:#3dffa8;color:#3dffa8">Approve Once</button>
          <button type="button" class="jv-chip" id="btn-apr-no" style="border-color:#ff6a5e;color:#ff867c">Decline</button>
        </div>
      </div>
      <h2 class="jv-sub-h">Top Apps</h2>
      <dl id="sys-apps"><dd class="jv-hint" style="grid-column:1/-1;text-align:left">Sampling processes…</dd></dl>
      <h2 class="jv-sub-h">Reminders</h2>
      <ul id="sys-rem" class="jv-rem-list"><li class="jv-hint" style="border:0;padding:0">Say "remind me to … in 10 minutes"</li></ul>
    </aside>
  </main>

  <form class="jv-bar" id="cmd-form">
    <svg class="jv-dock-wave" viewBox="0 0 860 64" preserveAspectRatio="none" aria-hidden="true">
      <defs><linearGradient id="dwg" x1="0" y1="0" x2="860" y2="0"><stop offset="0%" stop-color="#79bfed" stop-opacity=".1"/><stop offset="35%" stop-color="#79bfed" stop-opacity=".65"/><stop offset="70%" stop-color="#7c87dc" stop-opacity=".65"/><stop offset="100%" stop-color="#7c87dc" stop-opacity=".1"/></linearGradient></defs>
      <path d="M0 38 Q 110 12, 220 36 T 440 34 T 660 32 T 860 36" fill="none" stroke="url(#dwg)" stroke-width="2"/>
      <path d="M0 44 Q 130 56, 260 32 T 520 38 T 780 28 T 860 40" fill="none" stroke="#7c87dc" stroke-opacity=".35" stroke-width="1.4"/>
    </svg>
    <button type="button" class="jv-mic on" id="btn-mic" title="Toggle Microphone / Interrupt" aria-label="Toggle microphone">🎙</button>
    <input id="cmd-input" type="text" aria-label="Command input" placeholder="Say 'Chief…' or type any command (e.g. open whatsapp, draw 3d cube, weather)…" autocomplete="off" />
    <button type="submit" class="jv-icon" id="btn-send" title="Send" aria-label="Send command">➤</button>
  </form>

  <div class="jv-scrim" id="scrim-actions">
    <aside class="jv-drawer jv-actions">
      <div class="jv-drawer-head">
        <h2>Activity</h2>
        <button class="jv-icon" id="close-actions">✕</button>
      </div>
      <p class="jv-hint">Recent actions executed by Chief, newest first. Secrets are redacted.</p>
      <ol id="actions-list"></ol>
    </aside>
  </div>

  <div class="jv-scrim" id="scrim-settings">
    <aside class="jv-drawer">
      <div class="jv-drawer-head">
        <h2>Settings</h2>
        <button class="jv-icon" id="close-settings">✕</button>
      </div>
      <fieldset>
        <legend>Theme Accent</legend>
        <div class="jv-swatches" id="swatches"></div>
      </fieldset>
      <label>Execution Mode
        <select id="set-mode"></select>
      </label>
      <label>Pointer Speed
        <select id="set-speed"></select>
      </label>
      <label>AI Model
        <select id="set-model"></select>
      </label>
      <label>Voice
        <select id="set-voice"></select>
      </label>
      <label>Microphone
        <select id="set-mic"></select>
      </label>
      <label class="jv-check"><input type="checkbox" id="set-listening" /> Always-on Microphone Listening</label>
      <label class="jv-check"><input type="checkbox" id="set-handsfree" /> Hands-Free Mode (execute anything you say)</label>
      <label class="jv-check"><input type="checkbox" id="set-direct" /> Direct Commands (no wake word needed)</label>
      <label class="jv-check"><input type="checkbox" id="set-speak" /> Spoken Voice Replies (TTS)</label>
      <label class="jv-check"><input type="checkbox" id="set-widget" /> Floating 3D Neural Orb (Ctrl+Alt+U)</label>
      <label class="jv-check"><input type="checkbox" id="set-local-only" /> Local-Only Privacy Lock (block cloud egress)</label>
      <label>Pause before answering <output id="out-pause">0.7 s</output>
        <input type="range" id="set-pause" min="0.4" max="2.0" step="0.1" value="0.7" />
      </label>
    </aside>
  </div>
</div>

<script>
(() => {
  const ACCENTS = {
    selen:   { label: 'Selen glass', c: '#79bfed' },
    ultron:  { label: 'Ultron red',  c: '#ff2a1f' },
    neon:    { label: 'Neon blue',   c: '#2f9bff' },
    arc:     { label: 'Arc cyan',    c: '#3ee6ff' },
    crimson: { label: 'Crimson',    c: '#ff4d5e' },
    gold:    { label: 'Gold',       c: '#ffc247' },
    emerald: { label: 'Emerald',    c: '#3dffa8' },
    violet:  { label: 'Violet',     c: '#b388ff' },
  };

  // --- Exact Ultron 3D Neural Sphere (ported from neuralSphere.ts) ---
  function fire(mesh, count, gen = 5) {
    if (count >= 8) mesh.kick = Math.min(0.3, mesh.kick + 0.14);
    for (let k = 0; k < count && mesh.imp.length < 480; k++) {
      const a = Math.floor(Math.random() * mesh.adj.length);
      const nb = mesh.adj[a];
      if (nb.length) mesh.imp.push({ a, b: nb[Math.floor(Math.random() * nb.length)], u: 0, gen, speed: 0.035 + Math.random() * 0.03 });
    }
  }

  function makeMesh(shell = 560, inner = 180, links = 3, sparks = 80) {
    const n = shell + inner;
    const pts = new Float32Array(n * 3);
    const seed = new Float32Array(n);
    let s = 7;
    const rnd = () => ((s = (s * 16807) % 2147483647) / 2147483647);
    const golden = Math.PI * (3 - Math.sqrt(5));
    for (let i = 0; i < n; i++) {
      let x, y, z, r;
      if (i < shell) {
        y = 1 - (i / (shell - 1)) * 2;
        const ring = Math.sqrt(1 - y * y);
        x = Math.cos(golden * i) * ring;
        z = Math.sin(golden * i) * ring;
        r = 0.72 + rnd() * 0.32;
      } else {
        const u = rnd() * 2 - 1, a = rnd() * Math.PI * 2, ring = Math.sqrt(1 - u * u);
        x = Math.cos(a) * ring; y = u; z = Math.sin(a) * ring;
        r = 0.08 + Math.pow(rnd(), 0.7) * 0.6;
      }
      pts.set([x * r, y * r, z * r], i * 3);
      seed[i] = rnd() * Math.PI * 2;
    }
    const edges = [];
    const seen = new Set();
    for (let i = 0; i < n; i++) {
      const near = [];
      for (let j = 0; j < n; j++) {
        if (j === i) continue;
        const dx = pts[i * 3] - pts[j * 3], dy = pts[i * 3 + 1] - pts[j * 3 + 1], dz = pts[i * 3 + 2] - pts[j * 3 + 2];
        near.push([dx * dx + dy * dy + dz * dz, j]);
      }
      near.sort((a, b) => a[0] - b[0]);
      for (const [, j] of near.slice(0, i < shell ? links : links + 1)) {
        const key = Math.min(i, j) * n + Math.max(i, j);
        if (!seen.has(key)) { seen.add(key); edges.push(i, j); }
      }
    }
    const adj = Array.from({ length: n }, () => []);
    for (let e = 0; e < edges.length; e += 2) { adj[edges[e]].push(edges[e + 1]); adj[edges[e + 1]].push(edges[e]); }
    const sp = new Float32Array(sparks * 2);
    for (let k = 0; k < sparks; k++) { sp[k * 2] = Math.floor(rnd() * (edges.length / 2)); sp[k * 2 + 1] = rnd(); }
    return { pts, seed, edges: Uint16Array.from(edges), sparks: sp, adj, imp: [], flash: new Float32Array(n), kick: 0 };
  }

  let proj = new Float32Array(0);
  function drawSphere(g, mesh, c, R, t, level, col) {
    const { pts, seed, edges, sparks } = mesh;
    const n = seed.length;
    if (proj.length !== n * 3) proj = new Float32Array(n * 3);
    mesh.kick *= 0.965;
    R *= 1 + 0.12 * Math.sin(t * 0.00033) + 0.05 * Math.sin(t * 0.00011 + 1) + mesh.kick;
    const cxp = c + R * 0.05 * Math.sin(t * 0.00021), cyp = c + R * 0.04 * Math.sin(t * 0.00017 + 2);
    const ay = t * 0.00016 + level * 0.4, ax = 0.35 + Math.sin(t * 0.00007) * 0.25;
    const cx = Math.cos(ax), sx = Math.sin(ax);
    const f = 3.2;
    for (let i = 0; i < n; i++) {
      const px = pts[i * 3], py = pts[i * 3 + 1], pz = pts[i * 3 + 2];
      const k = 1 + 0.2 * Math.sin(px * 5.2 + t * 0.0007) * Math.cos(py * 4.1 - t * 0.00055)
        + 0.13 * Math.sin(pz * 6.3 + py * 2 + t * 0.0009) + 0.04 * Math.sin(t * 0.0013 + seed[i])
        + level * (0.1 + 0.16 * Math.sin(t * 0.011 + seed[i] * 3));
      const sw = ay + 0.7 * Math.sin(t * 0.00031 + py * 2.4);
      const cy = Math.cos(sw), sy = Math.sin(sw);
      const x0 = px * k, y0 = py * k, z0 = pz * k;
      const x1 = x0 * cy + z0 * sy, z1 = -x0 * sy + z0 * cy;
      const y2 = y0 * cx - z1 * sx, z2 = y0 * sx + z1 * cx;
      const p = f / (f - z2);
      proj[i * 3] = cxp + x1 * R * p;
      proj[i * 3 + 1] = cyp + y2 * R * p;
      proj[i * 3 + 2] = z2;
    }

    g.save();
    g.globalCompositeOperation = 'lighter';
    const halo = g.createRadialGradient(c, c, 0, c, c, R * 1.25);
    halo.addColorStop(0, col + '55');
    halo.addColorStop(0.5, col + '18');
    halo.addColorStop(1, col + '00');
    g.fillStyle = halo;
    g.fillRect(c - R * 1.3, c - R * 1.3, R * 2.6, R * 2.6);

    for (let i = 0; i < 6; i++) {
      const a = t * 0.00022 * (i % 2 ? 1 : -1) + i * 0.9;
      const d = R * 0.42 * (0.55 + 0.45 * Math.sin(t * 0.0004 + i * 1.7));
      const bx = cxp + Math.cos(a) * d, by = cyp + Math.sin(a) * d * 0.8;
      const br = R * (0.42 + 0.18 * Math.sin(t * 0.0005 + i * 2) + level * 0.15);
      const blob = g.createRadialGradient(bx, by, 0, bx, by, br);
      blob.addColorStop(0, col + '55');
      blob.addColorStop(0.55, col + '14');
      blob.addColorStop(1, col + '00');
      g.fillStyle = blob;
      g.fillRect(bx - br, by - br, br * 2, br * 2);
    }

    const lw = Math.max(0.6, R / 260);
    for (let layer = 0; layer < 3; layer++) {
      g.beginPath();
      for (let e = 0; e < edges.length; e += 2) {
        const a = edges[e], b = edges[e + 1];
        const z = (proj[a * 3 + 2] + proj[b * 3 + 2]) / 2;
        if ((z < -0.33 ? 0 : z < 0.33 ? 1 : 2) !== layer) continue;
        const x0 = proj[a * 3], y0 = proj[a * 3 + 1], x1 = proj[b * 3], y1 = proj[b * 3 + 1];
        const bend = 0.32 * Math.sin(seed[a] * 5 + seed[b] + t * 0.0006);
        g.moveTo(x0, y0);
        g.quadraticCurveTo((x0 + x1) / 2 - (y1 - y0) * bend, (y0 + y1) / 2 + (x1 - x0) * bend, x1, y1);
      }
      g.strokeStyle = col;
      g.globalAlpha = (0.10 + layer * 0.12) * (0.8 + level * 0.6);
      g.lineWidth = lw * (2.2 + layer * 0.8);
      g.stroke();
      g.globalAlpha = (0.25 + layer * 0.25) * (0.85 + level * 0.5);
      g.strokeStyle = layer === 2 ? '#ffb59e' : col;
      g.lineWidth = lw * (0.45 + layer * 0.3);
      g.stroke();
    }

    const speed = 0.0004 + level * 0.0025;
    g.fillStyle = '#ffffff';
    for (let k = 0; k < sparks.length; k += 2) {
      const e = sparks[k] * 2;
      const u = (sparks[k + 1] + t * speed) % 1;
      const a = edges[e], b = edges[e + 1];
      const x = proj[a * 3] + (proj[b * 3] - proj[a * 3]) * u;
      const y = proj[a * 3 + 1] + (proj[b * 3 + 1] - proj[a * 3 + 1]) * u;
      const z = proj[a * 3 + 2];
      g.globalAlpha = 0.35 + 0.5 * (z + 1) / 2;
      g.beginPath();
      g.arc(x, y, lw * (1.2 + z), 0, Math.PI * 2);
      g.fill();
    }

    const next = [];
    g.lineCap = 'round';
    for (const m of mesh.imp) {
      m.u += m.speed * (1 + level);
      const ax = proj[m.a * 3], ay = proj[m.a * 3 + 1], bx = proj[m.b * 3], by = proj[m.b * 3 + 1];
      const u = Math.min(m.u, 1);
      const hx = ax + (bx - ax) * u, hy = ay + (by - ay) * u;
      const t0 = Math.max(0, u - 0.8);
      const near = 0.55 + 0.45 * (proj[m.b * 3 + 2] + 1) / 2;
      g.globalAlpha = 0.75 * near;
      g.strokeStyle = col;
      g.lineWidth = lw * 6;
      g.beginPath();
      g.moveTo(ax + (bx - ax) * t0, ay + (by - ay) * t0);
      g.lineTo(hx, hy);
      g.stroke();
      g.globalAlpha = 0.95 * near;
      g.strokeStyle = '#ffc2a8';
      g.lineWidth = lw * 2;
      g.stroke();
      g.fillStyle = '#ffffff';
      g.beginPath();
      g.arc(hx, hy, lw * 3.2, 0, Math.PI * 2);
      g.fill();
      if (m.u < 1) next.push(m);
      else {
        mesh.flash[m.b] = 1;
        if (m.gen > 0) {
          const nb = mesh.adj[m.b];
          const kids = 1 + (Math.random() < 0.45 ? 1 : 0);
          for (let k = 0; k < kids && next.length < 480; k++) {
            const c2 = nb[Math.floor(Math.random() * nb.length)];
            if (c2 !== m.a) next.push({ a: m.b, b: c2, u: 0, gen: m.gen - 1, speed: m.speed });
          }
        }
      }
    }
    mesh.imp = next;
    for (let i = 0; i < n; i++) {
      const fl = mesh.flash[i];
      if (fl < 0.02) continue;
      const glow = g.createRadialGradient(proj[i * 3], proj[i * 3 + 1], 0, proj[i * 3], proj[i * 3 + 1], lw * 9 * fl);
      glow.addColorStop(0, '#ffffff');
      glow.addColorStop(0.3, '#ff6a3d');
      glow.addColorStop(1, col + '00');
      g.globalAlpha = fl;
      g.fillStyle = glow;
      g.fillRect(proj[i * 3] - lw * 9, proj[i * 3 + 1] - lw * 9, lw * 18, lw * 18);
      mesh.flash[i] = fl * 0.9;
    }

    const r = R * (0.22 + level * 0.25 + 0.02 * Math.sin(t / 500));
    const core = g.createRadialGradient(cxp, cyp, 0, cxp, cyp, r);
    core.addColorStop(0, '#ffffff');
    core.addColorStop(0.25, '#ffd2b8cc');
    core.addColorStop(0.6, col + '55');
    core.addColorStop(1, col + '00');
    g.globalAlpha = 0.9;
    g.fillStyle = core;
    g.beginPath();
    g.arc(cxp, cyp, r, 0, Math.PI * 2);
    g.fill();
    g.restore();
  }

  // --- UI State & Live SSE Connection ---
  const elRoot = document.getElementById('root');
  const elLog = document.getElementById('log-body');
  const elStatus = document.getElementById('status-txt');
  const elLive = document.getElementById('live-heard');
  const elMic = document.getElementById('btn-mic');
  const elInput = document.getElementById('cmd-input');
  const elArtBox = document.getElementById('art-box');
  const elArtImg = document.getElementById('art-img');
  const canvas = document.getElementById('sphere');
  const ctx = canvas.getContext('2d');
  const mesh = makeMesh();

  let phase = 'idle';
  let lastPhase = '';
  let targetLevel = 0;
  let smoothLevel = 0;
  let accentKey = 'ultron';
  let artVersion = 0;
  let settingsPopulated = false;
  let escLast = 0;

  const STATUS_LABELS = {
    idle: 'LISTENING · SAY "CHIEF"',
    follow: 'LISTENING · FOLLOW-UP',
    hearing: 'HEARING YOU',
    thinking: 'PROCESSING',
    speaking: 'SPEAKING',
    paused: 'STANDBY · MIC OFF',
    error: 'MIC ERROR',
    starting: 'INITIALIZING',
  };

  function applyAccent(k) {
    accentKey = ACCENTS[k] ? k : 'ultron';
    document.documentElement.style.setProperty('--acc', ACCENTS[accentKey].c);
    document.querySelectorAll('#swatches button').forEach((b) => b.classList.toggle('on', b.dataset.acc === accentKey));
  }

  function renderClock() {
    const d = new Date();
    document.getElementById('clk-time').textContent = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    document.getElementById('clk-date').textContent = d.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' });
  }
  renderClock();
  setInterval(renderClock, 1000);

  function renderLog(lines) {
    if (!Array.isArray(lines) || !lines.length) return;
    elLog.innerHTML = '';
    for (const ln of lines.slice(-60)) {
      const p = document.createElement('p');
      p.className = 'jv-line jv-' + (ln.role === 'user' ? 'user' : ln.role === 'chief' ? 'chief' : 'system');
      const b = document.createElement('b');
      b.textContent = ln.role === 'user' ? 'You' : ln.role === 'chief' ? 'Chief' : 'System';
      p.appendChild(b);
      p.appendChild(document.createTextNode(ln.text || ''));
      elLog.appendChild(p);
    }
    elLog.scrollTop = elLog.scrollHeight;
  }

  function populateSelect(id, items, val) {
    const sel = document.getElementById(id);
    sel.innerHTML = '';
    for (const item of items) {
      const opt = document.createElement('option');
      if (Array.isArray(item)) { opt.value = item[0]; opt.textContent = item[1]; }
      else { opt.value = item; opt.textContent = item; }
      sel.appendChild(opt);
    }
    if (val !== undefined) sel.value = val;
  }

  function applyState(st) {
    if (!st) return;
    phase = st.phase || 'idle';
    elRoot.className = 'jv jv-' + phase;
    const direct = st.settings && st.settings.direct_commands;
    const hf = st.settings && st.settings.hands_free;
    const listening = st.settings && st.settings.listening;
    elStatus.textContent = (phase === 'idle' && listening)
      ? (hf ? 'HANDS-FREE · LISTENING' : (direct ? 'LISTENING · DIRECT' : 'LISTENING · SAY "CHIEF"'))
      : (STATUS_LABELS[phase] || phase.toUpperCase());
    elMic.classList.toggle('on', Boolean(listening));
    elMic.textContent = (phase === 'speaking' || phase === 'thinking') ? '■' : (listening ? '🎙' : '🔇');
    if (typeof st.level === 'number') targetLevel = Math.max(0, Math.min(1, st.level));
    if (typeof st.heard_live === 'string') elLive.textContent = st.heard_live ? `“${st.heard_live}”` : '';
    if (st.transcript) renderLog(st.transcript);

    const cfg = st.settings || {};
    applyAccent(cfg.accent || 'ultron');
    document.getElementById('mode-badge').textContent = String(cfg.mode || 'drive').toUpperCase();
    document.getElementById('sys-brain').textContent = cfg.model || '—';
    document.getElementById('sys-mode').textContent = cfg.mode || 'drive';
    document.getElementById('sys-first').textContent = st.first_word_ms ? (st.first_word_ms / 1000).toFixed(2) + ' s' : '—';
    document.getElementById('sys-ears').textContent = listening ? (hf ? 'Hands-Free · Always-On' : (direct ? 'Always-On · Direct' : 'Wake · "Chief"')) : 'Muted';
    document.getElementById('sys-voice').textContent = cfg.voice || 'Indian Male (Prabhat)';

    const sys = st.telemetry || {};
    document.getElementById('sys-cpuram').textContent = `${sys.cpu_pct ?? 0}% · ${sys.ram_pct ?? 0}%`;
    document.getElementById('sys-bat').textContent = sys.battery_pct == null ? 'AC / Desktop' : `${sys.battery_pct}%${sys.power_plugged ? ' ⚡' : ''}`;
    document.getElementById('sys-disk').textContent = sys.disk_free_gb ? `${sys.disk_free_gb} GB free` : '—';

    if (Array.isArray(sys.top_apps) && sys.top_apps.length) {
      const dl = document.getElementById('sys-apps');
      dl.innerHTML = '';
      for (const a of sys.top_apps) {
        const dt = document.createElement('dt'); dt.textContent = a.app;
        const dd = document.createElement('dd'); dd.textContent = `${a.ram_mb} MB`;
        dl.appendChild(dt); dl.appendChild(dd);
      }
    }

    const remEl = document.getElementById('sys-rem');
    if (Array.isArray(st.reminders) && st.reminders.length) {
      remEl.innerHTML = '';
      for (const r of st.reminders.slice(0, 5)) {
        const li = document.createElement('li');
        const sp = document.createElement('span'); sp.textContent = r.text;
        const tm = document.createElement('time'); tm.textContent = r.when;
        li.appendChild(sp); li.appendChild(tm);
        remEl.appendChild(li);
      }
    } else {
      remEl.innerHTML = '<li class="jv-hint" style="border:0;padding:0">Say "remind me to … in 10 minutes"</li>';
    }

    if (st.art_version && st.art_version !== artVersion) {
      artVersion = st.art_version;
      elArtImg.src = '/v1/chief/art.png?v=' + artVersion;
      elArtBox.classList.add('show');
    }

    if (!settingsPopulated && st.catalog) {
      settingsPopulated = true;
      populateSelect('set-mode', st.catalog.modes || ['drive', 'dry-run', 'guide'], cfg.mode);
      populateSelect('set-speed', st.catalog.speeds || ['instant', 'fast', 'balanced', 'slow', 'teach'], cfg.mouse_speed || 'balanced');
      populateSelect('set-model', st.catalog.models || [], cfg.model);
      populateSelect('set-voice', st.catalog.voices || [], cfg.voice);
      populateSelect('set-mic', [['', 'Auto (Physical Mic)'], ...(st.catalog.mics || []).map((m) => [m, m])], cfg.mic || '');
    }
    const cp = st.control_plane || {};
    document.getElementById('screen-indicator').classList.toggle('on', Boolean(st.screen_sharing_active));
    document.getElementById('set-local-only').checked = Boolean(cp.local_only);
    const tlEl = document.getElementById('task-timeline');
    const pvEl = document.getElementById('plan-ver');
    const hintEl = document.getElementById('next-step-hint');
    const pauseBtn = document.getElementById('btn-pause-task');
    pauseBtn.textContent = cp.paused ? 'Resume Task' : 'Pause Task';
    pauseBtn.dataset.paused = cp.paused ? '1' : '0';
    if (cp.active_task) {
      const confPct = Math.round((cp.active_task.confidence ?? 1) * 100);
      const nxt = cp.active_task.next_action ? ` · Next: ${cp.active_task.next_action}` : '';
      const blk = (cp.active_task.blockers && cp.active_task.blockers.length) ? ` · Blocker: ${cp.active_task.blockers[0]}` : '';
      hintEl.textContent = `Now: ${cp.active_task.current_action || cp.active_task.goal} (${confPct}% conf)${nxt}${blk}`;
    } else {
      hintEl.textContent = '';
    }
    if (cp.active_task && Array.isArray(cp.active_task.steps) && cp.active_task.steps.length) {
      pvEl.textContent = 'v' + (cp.active_task.plan_version || 1);
      tlEl.innerHTML = '';
      for (const s of cp.active_task.steps) {
        const li = document.createElement('li');
        const sp = document.createElement('span'); sp.textContent = s.description || s.step_id;
        const bg = document.createElement('span'); bg.className = 'jv-badge-st'; bg.textContent = s.status || 'queued';
        li.appendChild(sp); li.appendChild(bg);
        tlEl.appendChild(li);
      }
    } else if (st.overlay && st.overlay.count > 0) {
      pvEl.textContent = String(st.overlay.mode || 'TEACH').toUpperCase();
      tlEl.innerHTML = '';
      for (const sh of (st.overlay.shapes || []).filter((x) => x.label)) {
        const li = document.createElement('li');
        const sp = document.createElement('span'); sp.textContent = sh.label;
        const bg = document.createElement('span'); bg.className = 'jv-badge-st'; bg.textContent = sh.kind;
        li.appendChild(sp); li.appendChild(bg);
        tlEl.appendChild(li);
      }
    } else {
      pvEl.textContent = 'IDLE';
      tlEl.innerHTML = '<li class="jv-hint" style="border:0;padding:0">No active multi-step plan.</li>';
    }
    const aprCard = document.getElementById('approval-card');
    if (cp.pending_approval) {
      aprCard.classList.add('show');
      aprCard.dataset.aprId = cp.pending_approval.approval_id || '';
      document.getElementById('apr-title').textContent = `Approval Required · ${String(cp.pending_approval.risk_level || 'high').toUpperCase()}`;
      document.getElementById('apr-body').textContent = `${cp.pending_approval.operation} → ${cp.pending_approval.destination || cp.pending_approval.target_app} (${cp.pending_approval.expires_in_s}s left)`;
    } else {
      aprCard.classList.remove('show');
      aprCard.dataset.aprId = '';
    }
    document.getElementById('set-listening').checked = Boolean(cfg.listening);
    document.getElementById('set-handsfree').checked = Boolean(cfg.hands_free);
    document.getElementById('set-direct').checked = Boolean(cfg.direct_commands);
    document.getElementById('set-speak').checked = cfg.speak !== false;
    document.getElementById('set-widget').checked = cfg.widget !== false;
    if (cfg.pause_s) {
      document.getElementById('set-pause').value = cfg.pause_s;
      document.getElementById('out-pause').textContent = Number(cfg.pause_s).toFixed(1) + ' s';
    }
  }

  async function postJson(url, body) {
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {}) });
    return r.json().catch(() => ({}));
  }

  // Build accent swatches
  const swWrap = document.getElementById('swatches');
  for (const [k, v] of Object.entries(ACCENTS)) {
    const b = document.createElement('button');
    b.type = 'button';
    b.dataset.acc = k;
    b.title = v.label;
    b.style.setProperty('--sw', v.c);
    b.onclick = () => { applyAccent(k); postJson('/v1/chief/settings', { accent: k }); };
    swWrap.appendChild(b);
  }

  document.getElementById('cmd-form').onsubmit = (e) => {
    e.preventDefault();
    const txt = elInput.value.trim();
    if (!txt) return;
    elInput.value = '';
    fire(mesh, 10, 6);
    postJson('/v1/chief/command', { text: txt });
  };

  document.querySelectorAll('[data-cmd]').forEach((b) => {
    b.onclick = () => { fire(mesh, 10, 6); postJson('/v1/chief/command', { text: b.dataset.cmd }); };
  });
  document.querySelectorAll('[data-art]').forEach((b) => {
    b.onclick = () => postJson('/v1/chief/art_action', { action: b.dataset.art });
  });

  const toggleCore = () => postJson('/v1/chief/toggle_mic', {});
  document.getElementById('btn-core').onclick = toggleCore;
  document.getElementById('btn-mic').onclick = toggleCore;
  document.getElementById('btn-stop-top').onclick = () => postJson('/v1/chief/stop', {});

  const scrimAct = document.getElementById('scrim-actions');
  const scrimSet = document.getElementById('scrim-settings');
  document.getElementById('btn-actions').onclick = async () => {
    scrimAct.classList.add('open');
    const data = await fetch('/v1/chief/actions').then((r) => r.json()).catch(() => ({ actions: [] }));
    const ol = document.getElementById('actions-list');
    ol.innerHTML = '';
    for (const a of (data.actions || [])) {
      const li = document.createElement('li');
      const head = document.createElement('div');
      const b = document.createElement('b'); b.textContent = `[${a.mode}] ${a.title}`;
      const tm = document.createElement('time'); tm.textContent = a.status || 'done';
      head.appendChild(b); head.appendChild(tm);
      const sp = document.createElement('span'); sp.textContent = a.answer || '';
      li.appendChild(head); li.appendChild(sp);
      ol.appendChild(li);
    }
  };
  document.getElementById('close-actions').onclick = () => scrimAct.classList.remove('open');
  scrimAct.onclick = (e) => { if (e.target === scrimAct) scrimAct.classList.remove('open'); };

  document.getElementById('btn-settings').onclick = () => scrimSet.classList.add('open');
  document.getElementById('close-settings').onclick = () => scrimSet.classList.remove('open');
  scrimSet.onclick = (e) => { if (e.target === scrimSet) scrimSet.classList.remove('open'); };

  const bindSetting = (id, key, prop = 'value', parse = (v) => v) => {
    document.getElementById(id).onchange = (e) => postJson('/v1/chief/settings', { [key]: parse(e.target[prop]) });
  };
  bindSetting('set-mode', 'mode');
  bindSetting('set-speed', 'mouse_speed');
  bindSetting('set-model', 'model');
  bindSetting('set-voice', 'voice');
  bindSetting('set-mic', 'mic');
  bindSetting('set-listening', 'listening', 'checked', Boolean);
  bindSetting('set-handsfree', 'hands_free', 'checked', Boolean);
  bindSetting('set-direct', 'direct_commands', 'checked', Boolean);
  bindSetting('set-speak', 'speak', 'checked', Boolean);
  bindSetting('set-widget', 'widget', 'checked', Boolean);
  bindSetting('set-local-only', 'local_only', 'checked', Boolean);

  document.getElementById('btn-pause-task').onclick = (e) => {
    const currentlyPaused = e.currentTarget.dataset.paused === '1';
    postJson('/v1/chief/pause_resume', { paused: !currentlyPaused });
  };
  document.getElementById('btn-clear-overlay').onclick = () => postJson('/v1/chief/clear_overlay', {});
  document.getElementById('btn-apr-yes').onclick = () => {
    const id = document.getElementById('approval-card').dataset.aprId || '';
    postJson('/v1/chief/approve', { approved: true, approval_id: id });
  };
  document.getElementById('btn-apr-no').onclick = () => {
    const id = document.getElementById('approval-card').dataset.aprId || '';
    postJson('/v1/chief/approve', { approved: false, approval_id: id });
  };
  document.getElementById('set-pause').oninput = (e) => {
    document.getElementById('out-pause').textContent = Number(e.target.value).toFixed(1) + ' s';
  };
  bindSetting('set-pause', 'pause_s', 'value', Number);

  window.addEventListener('keydown', (e) => {
    const typing = e.target && e.target.closest && e.target.closest('input,textarea,select');
    if (e.code === 'Space' && !typing) {
      e.preventDefault();
      toggleCore();
    } else if (e.key === 'Escape') {
      if (scrimSet.classList.contains('open')) scrimSet.classList.remove('open');
      else if (scrimAct.classList.contains('open')) scrimAct.classList.remove('open');
      else {
        const now = performance.now();
        if (now - escLast <= 1000) {
          escLast = 0;
          postJson('/v1/chief/stop', {});
        } else {
          escLast = now;
        }
      }
    }
  });

  // Initial load + EventSource live updates
  fetch('/v1/chief/state').then((r) => r.json()).then(applyState).catch(() => {});
  function connectSSE() {
    const es = new EventSource('/v1/chief/events');
    es.onmessage = (ev) => {
      try { applyState(JSON.parse(ev.data)); } catch {}
    };
    es.onerror = () => { es.close(); setTimeout(connectSSE, 2000); };
  }
  connectSSE();

  // 60 FPS Neural Sphere Animation Loop
  function frame(t) {
    requestAnimationFrame(frame);
    const synthSpeak = phase === 'speaking' && targetLevel < 0.05 ? 0.36 + 0.24 * Math.sin(t / 90) * Math.sin(t / 233) : targetLevel;
    smoothLevel += (Math.min(1, synthSpeak) - smoothLevel) * 0.25;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const size = canvas.clientWidth || 360;
    if (canvas.width !== Math.round(size * dpr)) canvas.width = canvas.height = Math.round(size * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, size, size);
    const col = ACCENTS[accentKey].c;
    if (phase !== lastPhase) {
      fire(mesh, phase === 'thinking' ? 14 : phase === 'idle' ? 2 : 8, 6);
      lastPhase = phase;
    }
    const rate = phase === 'thinking' ? 0.45 : (phase === 'idle' || phase === 'paused') ? 0.015 : 0.04 + smoothLevel * 0.85;
    if (Math.random() < rate) fire(mesh, 1 + Math.floor(smoothLevel * 3), 4);
    drawSphere(ctx, mesh, size / 2, size * 0.26, t, smoothLevel, col);
  }
  requestAnimationFrame(frame);
})();
</script>
</body>
</html>
"""
