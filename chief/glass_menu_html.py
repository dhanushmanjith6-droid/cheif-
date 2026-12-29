"""CHIEF 5.0 Neon Glass Context Menu (`/menu`) & Deep-Violet Frosted Glass Settings Card (`/settings`).

Visual design matched directly to the user's 3 reference images:
- **Neon Glass Context Menu (Image 3):** Ultra-dark obsidian frosted glass with signature diagonal
  dual-corner neon edge lighting (violet `#a855f7` top-right corner + cyan `#22d3ee` bottom-left corner),
  top inline frosted `type a command or search` bar (live filters menu items or runs command on Enter),
  subtle grouped sections (`Actions`, `Workspace`, `System`), and all 15 items with custom 3D glass SVG icons.
- **Deep-Violet Frosted Settings Card (Image 1):** Charcoal-violet translucent gradient surface with
  crisp lavender rim, circular icon badges (`#2c2b40` slate -> glowing violet `#7c63f5` on hover/open),
  `3px` vertical left violet active bar, Title + muted Subtitle rows, rotating `>` chevrons, Dark/Light
  mode support, all 7 expandable sections, and all 10 secure DeepSeek API Key Management controls.
- Zero emojis, zero external assets, and zero API keys stored in browser `localStorage`.
"""

from __future__ import annotations

from .glass_icons import get_icon_css, get_icon_svg

_ICON_CSS = get_icon_css()

_SEARCH_SVG = (
    '<svg class="srch-ico" width="15" height="15" viewBox="0 0 24 24" fill="none" '
    'xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
    '<circle cx="11" cy="11" r="6.8" stroke="#94a3b8" stroke-width="1.8"/>'
    '<path d="M16.2 16.2L20.5 20.5" stroke="#94a3b8" stroke-width="1.8" stroke-linecap="round"/></svg>'
)

_CHEVRON_SVG = (
    '<svg class="chev" width="16" height="16" viewBox="0 0 24 24" fill="none" '
    'xmlns="http://www.w3.org/2000/svg" aria-hidden="true">'
    '<path d="M9.5 6.5L15 12l-5.5 5.5" stroke="currentColor" stroke-width="1.9" '
    'stroke-linecap="round" stroke-linejoin="round"/></svg>'
)


def _ico_badge(name: str, size: int = 18, uid: str = "") -> str:
    return f'<span class="ico-circle">{get_icon_svg(name, size=size, uid_prefix=uid or f"s_{name}_")}</span>'


def _menu_item_html(item_id: str, label: str, action: str, icon_key: str, kind: str = "") -> str:
    cls = "m-item"
    if kind == "danger":
        cls += " danger"
    elif kind == "subtle":
        cls += " subtle"
    badge = f'<span class="m-pill" id="pill-{item_id}"></span>' if kind == "toggle" else ""
    return (
        f'<button class="{cls}" id="menu-{item_id}" data-action="{action}" data-label="{label.lower()}" type="button">'
        f'<span class="m-ico">{get_icon_svg(icon_key, size=17, uid_prefix=f"dm_{item_id}_")}</span>'
        f'<span class="m-lbl">{label}</span>{badge}</button>'
    )


def _build_menu_html() -> str:
    actions_group = "".join(
        [
            _menu_item_html("start_task", "Start Task", "task", "start_task"),
            _menu_item_html("ask_chief", "Ask CHIEF", "ask", "chat"),
            _menu_item_html("voice_mode", "Voice Mode", "voice", "voice", "toggle"),
            _menu_item_html("computer_control", "Computer Control", "ctrl", "computer_control", "toggle"),
            _menu_item_html("ai_pointer", "AI Pointer", "pointer", "ai_pointer", "toggle"),
            _menu_item_html("screen_vision", "Screen Vision", "vision", "screen_vision"),
        ]
    )
    workspace_group = "".join(
        [
            _menu_item_html("files", "Files", "files", "files"),
            _menu_item_html("browser", "Browser", "browser", "browser"),
            _menu_item_html("coding", "Coding", "coding", "coding"),
            _menu_item_html("memory", "Memory", "memory", "memory"),
            _menu_item_html("history", "History", "history", "history"),
        ]
    )
    system_group = "".join(
        [
            _menu_item_html("settings", "Settings", "settings", "settings"),
            _menu_item_html("pause_resume", "Pause / Resume", "pause", "pause"),
            _menu_item_html("emergency_stop", "Emergency Stop", "stop", "emergency_stop", "danger"),
            _menu_item_html("exit", "Exit", "exit", "security", "subtle"),
        ]
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>CHIEF Neon Glass Menu</title>
<style>
:root{{
  --cyan:#79bfed;--violet:#7c87dc;--indigo:#65b2e3;
  --text:#eef6ff;--muted:#9eb7d8;--danger:#fb7185;--ok:#34d399;
}}
*{{box-sizing:border-box}}
html,body{{
  margin:0;padding:10px;width:100%;height:100%;overflow:hidden;color:var(--text);
  background:radial-gradient(circle at 86% 6%,rgba(124,135,220,.30),transparent 42%),radial-gradient(circle at 12% 94%,rgba(121,191,237,.30),transparent 44%),#070e1d;
  font:13.5px/1.4 "Segoe UI Variable","Segoe UI",system-ui,sans-serif;
}}
/* Selen Cosmic Glass Context Menu card with luminous ice-cyan + amethyst rim glow */
.neon-frame{{
  position:relative;height:100%;border-radius:19px;padding:1.4px;
  background:
    radial-gradient(circle at 98% 2%,rgba(124,135,220,.95) 0%,rgba(124,135,220,.32) 24%,transparent 48%),
    radial-gradient(circle at 2% 98%,rgba(121,191,237,.95) 0%,rgba(101,178,227,.36) 24%,transparent 48%),
    rgba(121,191,237,.22);
  box-shadow:
    10px -10px 30px -12px rgba(124,135,220,.46),
    -10px 10px 30px -12px rgba(121,191,237,.46),
    0 24px 48px rgba(4,10,24,.78);
  animation:pop .18s cubic-bezier(.16,1,.3,1);
}}
@keyframes pop{{from{{opacity:0;transform:translateY(-6px) scale(.98)}}to{{opacity:1;transform:none}}}}
.shell{{
  height:100%;display:flex;flex-direction:column;padding:12px;border-radius:18px;
  background:linear-gradient(155deg,rgba(15,29,54,.92) 0%,rgba(11,22,42,.95) 55%,rgba(24,26,56,.94) 100%);
  backdrop-filter:blur(26px) saturate(150%);-webkit-backdrop-filter:blur(26px) saturate(150%);
  box-shadow:inset 0 1px 0 rgba(210,234,255,.16);
}}
.srch-wrap{{
  display:flex;align-items:center;gap:8px;padding:8px 11px;border-radius:12px;
  background:rgba(255,255,255,.035);border:1px solid rgba(255,255,255,.10);
  transition:border-color .16s,box-shadow .16s;
}}
.srch-wrap:focus-within{{border-color:rgba(168,85,247,.62);box-shadow:0 0 0 2px rgba(168,85,247,.16),0 0 14px rgba(34,211,238,.12)}}
.srch-ico{{flex-shrink:0;opacity:.85}}
#m-search{{flex:1;background:transparent;border:0;outline:0;color:var(--text);font:13px "Segoe UI Variable","Segoe UI",sans-serif}}
#m-search::placeholder{{color:#64748b;font-style:italic}}
.st-chip{{font:600 9.5px/1 "Cascadia Mono",Consolas,monospace;text-transform:uppercase;letter-spacing:.1em;color:var(--cyan);padding:3px 6px;border-radius:999px;background:rgba(34,211,238,.10);border:1px solid rgba(34,211,238,.28)}}
.list{{flex:1;overflow-y:auto;padding:6px 2px 2px;scrollbar-width:thin;scrollbar-color:rgba(168,85,247,.28) transparent}}
.sec-lbl{{font:600 11px/1 "Segoe UI",sans-serif;color:#64748b;letter-spacing:.06em;padding:9px 8px 5px}}
.div{{height:1px;background:linear-gradient(90deg,transparent,rgba(255,255,255,.08),transparent);margin:6px 4px}}
.m-item{{
  width:100%;display:flex;align-items:center;gap:10px;padding:6px 8px;border-radius:11px;
  border:1px solid transparent;background:transparent;color:#cbd5e1;
  cursor:pointer;text-align:left;transition:background .15s,border-color .15s,color .15s,transform .15s;
}}
.m-item:hover{{
  background:linear-gradient(90deg,rgba(124,99,245,.18),rgba(34,211,238,.08));
  border-color:rgba(168,85,247,.34);color:#fff;transform:translateX(2px);
}}
.m-item.danger:hover{{background:rgba(225,29,72,.20);border-color:rgba(251,113,133,.50);color:#ffe4e6}}
.m-item.subtle{{opacity:.84}}
.m-ico{{display:inline-grid;place-items:center;width:24px;height:24px;border-radius:7px;background:rgba(255,255,255,.04);border:1px solid rgba(255,255,255,.07)}}
.m-item:hover .m-ico{{border-color:rgba(168,85,247,.45);background:rgba(124,99,245,.22)}}
.m-lbl{{flex:1;font-size:13px;font-weight:500}}
.m-pill{{font:600 9px/1 "Cascadia Mono",monospace;padding:3px 6px;border-radius:999px;border:1px solid rgba(148,163,184,.25);color:#64748b}}
.m-pill.on{{color:var(--ok);border-color:rgba(52,211,153,.50);background:rgba(52,211,153,.12)}}
.drawer{{display:none;flex-direction:column;gap:7px;padding:9px;margin-top:6px;border:1px solid rgba(168,85,247,.28);background:rgba(8,10,19,.88);border-radius:12px}}
.drawer.show{{display:flex}}
.drawer input{{width:100%;background:rgba(15,23,42,.85);border:1px solid rgba(148,163,184,.24);border-radius:8px;color:var(--text);padding:6px 9px;font:12.5px "Segoe UI",sans-serif;outline:none}}
.drawer input:focus{{border-color:var(--cyan)}}
.d-row{{display:flex;gap:6px;justify-content:flex-end}}
.d-btn{{padding:5px 11px;border-radius:8px;border:1px solid rgba(168,85,247,.48);background:linear-gradient(135deg,rgba(124,99,245,.42),rgba(34,211,238,.28));color:#fff;font:600 11.5px "Segoe UI",sans-serif;cursor:pointer}}
.d-btn.ghost{{background:transparent;border-color:rgba(148,163,184,.28);color:var(--muted)}}
.d-out{{max-height:80px;overflow-y:auto;font-size:11.5px;color:#cbd5e1;white-space:pre-wrap;padding:2px}}
{_ICON_CSS}
@media (prefers-reduced-motion:reduce){{.neon-frame,.m-item{{animation:none!important;transition:none!important}}}}
</style>
</head>
<body>
<div class="neon-frame">
  <div class="shell" id="menu-shell">
    <div class="srch-wrap">
      {_SEARCH_SVG}
      <input id="m-search" type="text" placeholder="type a command or search" autocomplete="off" aria-label="Type a command or search menu items" />
      <span class="st-chip" id="m-status" aria-live="polite">Idle</span>
    </div>
    <div style="display:flex;gap:5px;padding:6px 2px 0;font:600 9px/1 'Cascadia Mono',monospace;color:#94a3b8" aria-label="Privacy indicators">
      <span class="m-pill on" id="priv-cap">CAP</span>
      <span class="m-pill" id="priv-mic">MIC</span>
      <span class="m-pill on" id="priv-net">CLOUD</span>
    </div>
    <div class="list" id="menu-list" role="menu" aria-label="CHIEF quick actions">
      <div class="sec-lbl" data-sec="actions">Actions</div>
      {actions_group}
      <div class="div"></div>
      <div class="sec-lbl" data-sec="workspace">Workspace</div>
      {workspace_group}
      <div class="div"></div>
      <div class="sec-lbl" data-sec="system">System</div>
      {system_group}
    </div>
    <div class="drawer" id="m-drawer">
      <div style="font:600 10.5px 'Cascadia Mono',monospace;color:#c4b5fd;letter-spacing:.14em" id="d-title">ACTION</div>
      <input id="d-input" placeholder="Type command or query..." />
      <div class="d-out" id="d-out"></div>
      <div class="d-row">
        <button class="d-btn ghost" id="d-cancel" type="button">Cancel</button>
        <button class="d-btn" id="d-send" type="button">Run</button>
      </div>
    </div>
  </div>
</div>
<script>
const post=(u,b={{}})=>fetch(u,{{method:"POST",headers:{{"Content-Type":"application/json"}},body:JSON.stringify(b)}}).then(r=>r.json()).catch(()=>({{}}));
const $=id=>document.getElementById(id);
let curState={{settings:{{}},control_plane:{{}},pointer:{{}}}};
let pendingPrefix="";
function setPill(id,on){{const el=$(id);if(!el)return;el.textContent=on?"ON":"OFF";el.classList.toggle("on",!!on);}}
function sync(s){{
  curState=s||curState;
  const st=curState.settings||{{}};
  $("m-status").textContent=(curState.control_plane?.paused?"Paused":(curState.phase||"idle"));
  setPill("pill-voice_mode",!!st.listening);
  setPill("pill-computer_control",(st.mode||"drive")==="drive");
  setPill("pill-ai_pointer",st.pointer_enabled!==false);
  setPill("priv-cap",curState.screen_sharing_active!==false);
  setPill("priv-mic",!!st.listening);
  const loc=!!curState.control_plane?.local_only;
  const pn=$("priv-net");if(pn){{pn.textContent=loc?"LOCAL":"CLOUD";pn.classList.toggle("on",loc);}}
}}
document.addEventListener("keydown",e=>{{
  if(e.key==="ArrowDown"||e.key==="ArrowUp"){{
    const btns=[...document.querySelectorAll(".m-item")].filter(b=>b.style.display!=="none");
    if(!btns.length)return;
    const i=btns.indexOf(document.activeElement);
    const next=e.key==="ArrowDown"?(i+1)%btns.length:(i-1+btns.length)%btns.length;
    btns[next].focus();e.preventDefault();
  }}
}});
$("m-search").addEventListener("input",e=>{{
  const q=e.target.value.trim().toLowerCase();
  document.querySelectorAll(".m-item").forEach(btn=>{{
    btn.style.display=(!q||(btn.dataset.label||"").includes(q))?"flex":"none";
  }});
}});
$("m-search").addEventListener("keydown",async e=>{{
  if(e.key==="Enter"){{
    const q=$("m-search").value.trim();
    if(!q)return;
    await post("/v1/chief/command",{{text:q}});
    window.close();
  }}else if(e.key==="Escape")window.close();
}});
function openDrawer(title,placeholder,prefix=""){{
  pendingPrefix=prefix;
  $("d-title").textContent=title;
  $("d-input").placeholder=placeholder;
  $("d-input").value="";
  $("d-out").textContent="";
  $("m-drawer").classList.add("show");
  setTimeout(()=>$("d-input").focus(),40);
}}
async function submitDrawer(){{
  const v=$("d-input").value.trim();
  if(!v)return;
  const cmd=pendingPrefix?`${{pendingPrefix}} ${{v}}`:v;
  $("d-out").textContent="Running...";
  await post("/v1/chief/command",{{text:cmd}});
  $("d-out").textContent="Sent to CHIEF.";
}}
$("d-send").onclick=submitDrawer;
$("d-cancel").onclick=()=>$("m-drawer").classList.remove("show");
$("d-input").addEventListener("keydown",e=>{{if(e.key==="Enter")submitDrawer();if(e.key==="Escape")$("m-drawer").classList.remove("show");}});
document.addEventListener("keydown",e=>{{if(e.key==="Escape"&&!$("m-drawer").classList.contains("show"))window.close();}});
window.addEventListener("blur",()=>{{if(!$("m-drawer").classList.contains("show")&&document.activeElement!==$("m-search"))window.close();}});

$("menu-list").addEventListener("click",async e=>{{
  const btn=e.target.closest(".m-item");
  if(!btn)return;
  const a=btn.dataset.action;
  if(a==="task")openDrawer("START TASK","Describe the task to execute...");
  else if(a==="ask")openDrawer("ASK CHIEF","Ask a question or give guidance...");
  else if(a==="voice")await post("/v1/chief/settings",{{listening:!curState.settings?.listening}});
  else if(a==="ctrl")await post("/v1/chief/settings",{{mode:(curState.settings?.mode==="drive"?"dry-run":"drive")}});
  else if(a==="pointer")await post("/v1/chief/pointer",{{enabled:curState.settings?.pointer_enabled===false}});
  else if(a==="vision"){{await post("/v1/chief/command",{{text:"explain my screen"}});window.close();}}
  else if(a==="files")openDrawer("FILES","File name or folder to open...","open file");
  else if(a==="browser")openDrawer("BROWSER","Website or search query...","open");
  else if(a==="coding")openDrawer("CODING","Coding request or repo task...");
  else if(a==="memory"){{
    openDrawer("MEMORY","Remember a preference...","remember");
    const r=await fetch("/v1/chief/preferences").then(x=>x.json()).catch(()=>({{}}));
    const keys=Object.keys(r.preferences||{{}});
    $("d-out").textContent=keys.length?keys.map(k=>`- ${{k}}: ${{r.preferences[k].value}}`).join("\\n"):"No saved approved preferences yet.";
  }}
  else if(a==="history"){{
    openDrawer("HISTORY","Filter or run a follow-up...");
    const r=await fetch("/v1/chief/actions").then(x=>x.json()).catch(()=>({{}}));
    $("d-out").textContent=(r.actions||[]).slice(0,6).map(x=>`- [${{x.status}}] ${{x.title}}`).join("\\n")||"No task history yet.";
  }}
  else if(a==="settings"){{await post("/v1/chief/open_settings",{{}});window.close();}}
  else if(a==="pause")await post("/v1/chief/pause_resume",{{paused:!curState.control_plane?.paused}});
  else if(a==="stop")await post("/v1/chief/stop",{{}});
  else if(a==="exit"){{await post("/v1/chief/exit",{{}});window.close();}}
}});
fetch("/v1/chief/state").then(r=>r.json()).then(sync);
const es=new EventSource("/v1/chief/events");
es.onmessage=e=>{{try{{sync(JSON.parse(e.data))}}catch{{}}}};
</script>
</body>
</html>
"""


def _build_settings_html() -> str:
    sec_general = _ico_badge("chief_core", 18, "sg_gen_")
    sec_appear = _ico_badge("ai_pointer", 18, "sg_app_")
    sec_ai = _ico_badge("model_selector", 18, "sg_ai_")
    sec_api = _ico_badge("api_config", 18, "sg_api_")
    sec_status = get_icon_svg("api_status", size=14, uid_prefix="sg_stat_")
    sec_ctrl = _ico_badge("computer_control", 18, "sg_ctrl_")
    sec_voice = _ico_badge("voice", 18, "sg_vc_")
    sec_sec = _ico_badge("security", 18, "sg_sec_")

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>CHIEF Settings</title>
<style>
:root{{
  --accent:#65b2e3;--accent-bar:#79bfed;--cyan:#79bfed;
  --text:#eef6ff;--sub:#9eb7d8;--border:rgba(121,191,237,.32);
  --row-bg:rgba(20,39,72,.52);--row-active:rgba(66,108,168,.38);
  --circle-bg:rgba(121,191,237,.12);--ok:#34d399;--warn:#fbbf24;--err:#fb7185;
  --card-grad:linear-gradient(135deg,rgba(15,29,54,.95) 0%,rgba(26,52,92,.88) 52%,rgba(54,52,112,.84) 100%);
  --input-bg:rgba(9,19,38,.78);
}}
body.light-mode{{
  --text:#0f172a;--sub:#475569;--border:rgba(101,178,227,.36);
  --row-bg:rgba(255,255,255,.72);--row-active:rgba(101,178,227,.16);
  --circle-bg:rgba(101,178,227,.14);
  --card-grad:linear-gradient(135deg,rgba(244,249,255,.96) 0%,rgba(228,240,252,.92) 58%,rgba(224,228,252,.88) 100%);
  --input-bg:rgba(255,255,255,.90);
}}
*{{box-sizing:border-box}}
html,body{{
  margin:0;padding:10px;width:100%;height:100%;color:var(--text);
  background:radial-gradient(circle at 82% 16%,rgba(124,135,220,.30),transparent 46%),radial-gradient(circle at 12% 88%,rgba(121,191,237,.22),transparent 44%),#070e1d;
  font:13.5px/1.45 "Segoe UI Variable","Segoe UI",system-ui,sans-serif;
}}
body.light-mode{{background:linear-gradient(135deg,#ede9fe,#f8fafc)}}
body.high-contrast{{filter:contrast(1.18)}}
/* Frosted deep-violet glass card (Image 1 aesthetic) */
.card{{
  height:100%;display:flex;flex-direction:column;overflow:hidden;border-radius:18px;
  background:var(--card-grad);backdrop-filter:blur(26px) saturate(135%);-webkit-backdrop-filter:blur(26px) saturate(135%);
  border:1px solid var(--border);
  box-shadow:inset 0 1px 0 rgba(255,255,255,.16),0 26px 56px rgba(8,6,20,.62);
}}
.top{{display:flex;align-items:center;justify-content:space-between;padding:12px 16px;border-bottom:1px solid rgba(255,255,255,.08)}}
.top h1{{margin:0;font:700 13.5px/1 "Segoe UI Variable","Segoe UI",sans-serif;letter-spacing:.12em;color:var(--text)}}
.xbtn{{background:rgba(255,255,255,.06);border:1px solid var(--border);color:var(--sub);border-radius:8px;width:28px;height:28px;cursor:pointer}}
.xbtn:hover{{color:#fff;background:rgba(124,99,245,.35)}}
.scroll{{flex:1;overflow-y:auto;scrollbar-width:thin;scrollbar-color:rgba(139,116,255,.35) transparent}}
details{{
  position:relative;border-bottom:1px solid rgba(255,255,255,.065);
  background:var(--row-bg);transition:background .16s ease;
}}
details:last-child{{border-bottom:0}}
details::before{{
  content:"";position:absolute;left:0;top:0;bottom:0;width:3.5px;
  background:var(--accent-bar);opacity:0;transition:opacity .16s ease;
}}
details:hover,details[open]{{background:var(--row-active)}}
details:hover::before,details[open]::before{{opacity:1}}
summary{{
  list-style:none;display:flex;align-items:center;gap:14px;padding:14px 16px;
  cursor:pointer;user-select:none;
}}
summary::-webkit-details-marker{{display:none}}
.ico-circle{{
  display:grid;place-items:center;width:40px;height:40px;border-radius:50%;flex-shrink:0;
  background:var(--circle-bg);border:1px solid rgba(255,255,255,.10);
  transition:background .18s ease,box-shadow .18s ease,transform .18s ease;
}}
details:hover .ico-circle,details[open] .ico-circle{{
  background:var(--accent);border-color:rgba(196,181,253,.65);
  box-shadow:0 0 18px rgba(124,99,245,.58);transform:scale(1.03);
}}
.row-meta{{flex:1;display:flex;flex-direction:column;gap:2px;min-width:0}}
.row-title{{font-weight:600;font-size:14.5px;color:var(--text)}}
.row-sub{{font-size:12px;color:var(--sub);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}
.chev{{color:var(--sub);transition:transform .18s ease,color .18s ease;flex-shrink:0}}
details[open] .chev{{transform:rotate(90deg);color:var(--text)}}
.sec-body{{padding:6px 18px 15px 70px;display:flex;flex-direction:column;gap:9px;border-top:1px solid rgba(255,255,255,.06)}}
.row{{display:flex;align-items:center;justify-content:space-between;gap:10px}}
.row label{{color:var(--text);opacity:.88;font-size:12.5px}}
.col{{display:flex;flex-direction:column;gap:4px}}
.col label{{color:var(--text);opacity:.88;font-size:12px}}
input[type=text],input[type=password],input[type=url],select{{
  background:var(--input-bg);border:1px solid var(--border);border-radius:9px;
  color:var(--text);padding:7px 9px;font:12.5px "Segoe UI",sans-serif;outline:none;width:100%;
}}
input:focus,select:focus{{border-color:var(--accent-bar);box-shadow:0 0 0 2px rgba(124,99,245,.22)}}
input[type=range]{{accent-color:#8b74ff;width:136px}}
input[type=checkbox]{{accent-color:#8b74ff;width:16px;height:16px;cursor:pointer}}
.key-wrap{{display:flex;gap:6px;align-items:center}}
.btn-row{{display:flex;flex-wrap:wrap;gap:6px}}
.btn{{padding:6px 11px;border-radius:9px;border:1px solid rgba(167,139,250,.55);background:linear-gradient(135deg,#7c63f5,#5b4bc4);color:#fff;font:600 12px "Segoe UI",sans-serif;cursor:pointer;transition:transform .14s,filter .14s}}
.btn:hover{{filter:brightness(1.08);transform:translateY(-1px)}}
.btn.ghost{{background:rgba(255,255,255,.06);border-color:var(--border);color:var(--text)}}
.btn.danger{{background:rgba(225,29,72,.22);border-color:rgba(251,113,133,.50);color:#ffe4e6}}
.pill{{display:inline-flex;align-items:center;gap:5px;font:600 10.5px/1 "Cascadia Mono",monospace;padding:4px 8px;border-radius:999px;border:1px solid rgba(148,163,184,.30);color:var(--sub)}}
.pill.ok{{color:var(--ok);border-color:rgba(52,211,153,.55);background:rgba(52,211,153,.12)}}
.pill.err{{color:var(--err);border-color:rgba(251,113,133,.55);background:rgba(251,113,133,.12)}}
.pill.warn{{color:var(--warn);border-color:rgba(251,191,36,.55);background:rgba(251,191,36,.12)}}
.caps{{display:flex;flex-wrap:wrap;gap:5px}}
.note{{font-size:11.5px;color:var(--sub);min-height:1.2em}}
.status-msg{{font-size:12px;padding:7px 9px;border-radius:9px;background:rgba(15,14,28,.55);border:1px solid rgba(167,139,250,.28);color:#ddd6fe}}
body.light-mode .status-msg{{background:rgba(255,255,255,.78);color:#312e81}}
{_ICON_CSS}
@media (prefers-reduced-motion:reduce){{details,.ico-circle,.chev,.btn{{transition:none!important}}}}
</style>
</head>
<body>
<div class="card">
  <div class="top">
    <h1>CHIEF SETTINGS</h1>
    <button class="xbtn" id="s-close" title="Close">×</button>
  </div>
  <div class="scroll">

    <details id="sec-general">
      <summary>{sec_general}<div class="row-meta"><span class="row-title">General</span><span class="row-sub">Startup, floating orb &amp; notifications</span></div>{_CHEVRON_SVG}</summary>
      <div class="sec-body">
        <div class="row"><label>Launch at Windows startup</label><input type="checkbox" id="opt-autostart" /></div>
        <div class="row"><label>Floating icon visible</label><input type="checkbox" id="opt-widget" /></div>
        <div class="row"><label>Notifications</label><input type="checkbox" id="opt-notifications" /></div>
        <div class="row"><label>Animation intensity</label><input type="range" id="opt-anim-int" min="0.2" max="1.2" step="0.1" /></div>
        <div class="row"><label>Icon position</label><button class="btn ghost" id="btn-reset-pos" type="button">Reset Corner</button></div>
      </div>
    </details>

    <details id="sec-appearance">
      <summary>{sec_appear}<div class="row-meta"><span class="row-title">Appearance</span><span class="row-sub">Dark and Light Mode</span></div>{_CHEVRON_SVG}</summary>
      <div class="sec-body">
        <div class="row"><label>Surface Mode</label><select id="opt-ui-mode" style="width:165px"><option value="dark">Dark Mode</option><option value="light">Light Mode</option></select></div>
        <div class="row"><label>Text scale</label><select id="opt-text-scale" style="width:165px"><option value="100%">100%</option><option value="115%">115%</option><option value="130%">130%</option></select></div>
        <div class="row"><label>High contrast</label><input type="checkbox" id="opt-hi-contrast" /></div>
        <div class="row"><label>Icon style</label><select id="opt-icon-style" style="width:165px"><option value="glass_3d">3D Iridescent Glass Orb</option><option value="neural_mesh">Neural Mesh Sphere</option></select></div>
        <div class="row"><label>Color theme</label><select id="opt-accent" style="width:165px"><option value="iridescent-glass">Iridescent Ribbon Glass</option><option value="cyan-violet">Cyan / Violet Glass</option><option value="arctic-blue">Arctic Blue</option><option value="neon-prism">Neon Prism</option><option value="ultron-crimson">Ultron Crimson</option></select></div>
        <div class="row"><label>Icon size</label><input type="range" id="opt-orb-size" min="64" max="132" step="4" /></div>
        <div class="row"><label>Glow intensity</label><input type="range" id="opt-glow" min="0.2" max="1.4" step="0.1" /></div>
        <div class="row"><label>Animation speed</label><input type="range" id="opt-anim-spd" min="0.5" max="1.8" step="0.1" /></div>
        <div class="row"><label>Pointer color</label><input type="color" id="opt-ptr-color" value="#22d3ee" /></div>
        <div class="row"><label>Click ripple effects</label><input type="checkbox" id="opt-ptr-fx" /></div>
        <div class="row"><label>Reduced motion</label><input type="checkbox" id="opt-reduced" /></div>
      </div>
    </details>

    <details id="sec-ai">
      <summary>{sec_ai}<div class="row-meta"><span class="row-title">AI Settings</span><span class="row-sub">Active provider, model &amp; streaming</span></div>{_CHEVRON_SVG}</summary>
      <div class="sec-body">
        <div class="row"><label>Active provider</label><span class="pill ok" id="ai-provider-lbl">deepseek</span></div>
        <div class="row"><label>Active model</label><span class="note" id="ai-model-lbl">deepseek:deepseek-chat</span></div>
        <div class="row"><label>Temperature</label><input type="range" id="opt-temp" min="0" max="1.2" step="0.1" /></div>
        <div class="note" id="temp-note">Supported on selected model.</div>
        <div class="row"><label>Streaming responses</label><input type="checkbox" id="opt-stream" /></div>
        <div class="row"><label>Request latency</label><span class="note" id="ai-latency">—</span></div>
        <div class="row"><label>Token usage</label><span class="note" id="ai-usage">—</span></div>
      </div>
    </details>

    <details id="sec-api" open>
      <summary>{sec_api}<div class="row-meta"><span class="row-title">API Settings</span><span class="row-sub">DeepSeek API key &amp; connection</span></div>{_CHEVRON_SVG}</summary>
      <div class="sec-body">
        <div class="row">
          <span class="pill" id="api-status-badge">{sec_status}<span id="api-status-txt">Checking...</span></span>
          <label style="display:flex;align-items:center;gap:6px;font-size:12px"><input type="checkbox" id="api-enabled" checked /> Enabled</label>
        </div>
        <div class="col">
          <label for="api-provider">API Provider</label>
          <select id="api-provider">
            <option value="deepseek">DeepSeek (Default)</option>
            <option value="gemini">Google Gemini</option>
            <option value="openai">OpenAI</option>
            <option value="anthropic">Anthropic</option>
            <option value="openrouter">OpenRouter</option>
            <option value="ollama">Ollama (Local)</option>
            <option value="openai-compatible">OpenAI-Compatible</option>
          </select>
        </div>
        <div class="col">
          <label for="api-base-url">API Base URL</label>
          <input type="url" id="api-base-url" value="https://api.deepseek.com" placeholder="https://api.deepseek.com" />
        </div>
        <div class="col">
          <label for="api-key-input">API Key (<span id="api-key-state">Not saved</span>)</label>
          <div class="key-wrap">
            <input type="password" id="api-key-input" autocomplete="off" spellcheck="false" placeholder="Enter new API key (never shown after save)" />
            <button class="btn ghost" id="btn-key-eye" type="button" title="Temporary show/hide">Show</button>
          </div>
          <div class="note">Stored in Windows Credential Manager / DPAPI vault. Never written to browser localStorage or Git.</div>
        </div>
        <div class="btn-row">
          <button class="btn" id="btn-key-save" type="button">Save API Key</button>
          <button class="btn ghost" id="btn-api-test" type="button">Test Connection</button>
          <button class="btn ghost" id="btn-key-replace" type="button">Replace API Key</button>
          <button class="btn danger" id="btn-key-remove" type="button">Remove API Key</button>
        </div>
        <div class="col">
          <label for="api-model">Active Model</label>
          <div class="key-wrap">
            <select id="api-model"></select>
            <button class="btn ghost" id="btn-discover" type="button">Refresh</button>
          </div>
        </div>
        <div class="caps" id="model-caps"></div>
        <div class="btn-row">
          <button class="btn ghost" id="btn-set-default" type="button">Set as Default Model</button>
        </div>
        <div class="status-msg" id="api-msg">Ready. DeepSeek is selected as default provider.</div>
      </div>
    </details>

    <details id="sec-ctrl">
      <summary>{sec_ctrl}<div class="row-meta"><span class="row-title">Computer Control</span><span class="row-sub">AI pointer, vision &amp; permissions</span></div>{_CHEVRON_SVG}</summary>
      <div class="sec-body">
        <div class="row"><label>Control mode</label><select id="opt-mode" style="width:160px"><option value="drive">Drive (Active)</option><option value="dry-run">Dry-Run (Safe Preview)</option><option value="guide">Guide Only</option></select></div>
        <div class="row"><label>AI Arrow Pointer</label><input type="checkbox" id="opt-ptr-enabled" /></div>
        <div class="row"><label>Screen observation</label><input type="checkbox" id="opt-screen-obs" /></div>
        <div class="row"><label>Target highlighting</label><input type="checkbox" id="opt-ptr-hl" /></div>
        <div class="row"><label>Mouse speed</label><select id="opt-mouse-speed" style="width:160px"><option value="instant">instant</option><option value="fast">fast</option><option value="balanced">balanced</option><option value="slow">slow</option><option value="teach">teach</option></select></div>
        <div class="row"><label>Mouse permissions</label><input type="checkbox" id="perm-ui" checked /></div>
        <div class="row"><label>Keyboard / file permissions</label><input type="checkbox" id="perm-files" checked /></div>
        <div class="row"><button class="btn ghost" id="btn-restore-cursor" type="button">Restore Normal Windows Cursor</button></div>
      </div>
    </details>

    <details id="sec-always-on" open>
      <summary>{sec_voice}<div class="row-meta"><span class="row-title">Always-On Assistant</span><span class="row-sub">Wake word, startup, mic test, privacy &amp; health</span></div>{_CHEVRON_SVG}</summary>
      <div class="sec-body">
        <div class="note" style="font-weight:600;color:var(--cyan)">GENERAL</div>
        <div class="row"><label>Start with Windows</label><input type="checkbox" id="ao-autostart" /></div>
        <div class="row"><label>Start minimized in system tray</label><input type="checkbox" id="ao-start-min" checked /></div>
        <div class="row"><label>Invisible sphere until "Hey CHIEF"</label><input type="checkbox" id="ao-auto-hide" checked /></div>
        <div class="row"><label>Only respond to "Hey CHIEF" (strict)</label><input type="checkbox" id="ao-strict-wake" checked /></div>
        <div class="row"><label>Ignore speaker / YouTube output</label><input type="checkbox" id="ao-speaker-guard" checked /></div>
        <div class="row"><label>Indian accent mode (en-IN / Hinglish)</label><input type="checkbox" id="ao-indian-accent" checked /></div>
        <div class="row"><label>Enable always-on mode</label><input type="checkbox" id="ao-enabled" checked /></div>
        <div class="row"><label>Wake phrase</label><input type="text" id="ao-wake-phrase" value="Hey CHIEF" style="width:165px" /></div>
        <div class="row"><label>Conversation timeout (<span id="ao-timeout-lbl">15s</span>)</label><input type="range" id="ao-timeout" min="5" max="45" step="1" value="15" /></div>

        <div class="note" style="font-weight:600;color:var(--cyan);margin-top:6px">MICROPHONE</div>
        <div class="row"><label>Microphone device</label><select id="ao-mic" style="width:185px"></select></div>
        <div class="row"><label>Wake sensitivity</label><input type="range" id="ao-sens" min="0.2" max="0.9" step="0.05" value="0.65" /></div>
        <div class="row"><label>Microphone mute (immediate)</label><input type="checkbox" id="ao-mute" /></div>
        <div class="row"><label>Background noise / TV rejection</label><input type="checkbox" id="ao-noise-rej" checked /></div>
        <div class="btn-row"><button class="btn ghost" id="btn-ao-mic-test" type="button">Run Audio Input Test (1s)</button></div>
        <div class="note" id="ao-mic-test-out">No test run yet (in-memory only, never saved).</div>

        <div class="note" style="font-weight:600;color:var(--cyan);margin-top:6px">VOICE</div>
        <div class="row"><label>Wake-word engine</label><select id="ao-wake-engine" style="width:185px"><option value="local_whisper_vad">Local Whisper + VAD (Default)</option><option value="openwakeword">openWakeWord (ONNX)</option><option value="porcupine">Picovoice Porcupine</option></select></div>
        <div class="row"><label>Speech recognition model</label><select id="ao-stt-model" style="width:185px"><option value="small.en">Whisper small.en (Accurate)</option><option value="base.en">Whisper base.en (Fast)</option><option value="tiny.en">Whisper tiny.en (Ultra-Fast)</option><option value="base">Whisper base (Multilingual)</option></select></div>
        <div class="row"><label>Language</label><select id="ao-lang" style="width:185px"><option value="en-IN">English (India)</option><option value="en-US">English (US)</option><option value="hi-IN">Hindi</option><option value="te-IN">Telugu</option></select></div>
        <div class="row"><label>Voice selection</label><select id="ao-voice" style="width:185px"></select></div>
        <div class="row"><label>Speaking speed (<span id="ao-speed-lbl">1.0x</span>)</label><input type="range" id="ao-speed" min="0.75" max="1.5" step="0.05" value="1.0" /></div>
        <div class="row"><label>Voice volume</label><input type="range" id="ao-vol" min="0.1" max="1.0" step="0.05" value="0.95" /></div>
        <div class="row"><label>Acknowledgement chime</label><input type="checkbox" id="ao-chime" checked /></div>

        <div class="note" style="font-weight:600;color:var(--cyan);margin-top:6px">INDIAN ACCENT TRAINER (IN-MEMORY ONLY)</div>
        <div class="col">
          <label for="ao-cal-prompt">Calibration phrase to speak</label>
          <select id="ao-cal-prompt"></select>
        </div>
        <div class="btn-row">
          <button class="btn" id="btn-ao-train-accent" type="button">Train My Voice (Speak Phrase)</button>
        </div>
        <div class="key-wrap">
          <input type="text" id="ao-corr-heard" placeholder="If Chief heard (e.g. xalima)" />
          <input type="text" id="ao-corr-intended" placeholder="Should mean (e.g. Zaalima)" />
          <button class="btn ghost" id="btn-ao-add-corr" type="button">Teach</button>
        </div>
        <div class="status-msg" id="ao-accent-out">Indian accent profile ready (built-in + personal rules).</div>

        <div class="note" style="font-weight:600;color:var(--cyan);margin-top:6px">PRIVACY</div>
        <div class="caps">
          <span class="pill ok" id="ao-priv-local">Local Wake: ON</span>
          <span class="pill ok" id="ao-priv-cloud">Standby Cloud: 0 B</span>
          <span class="pill ok" id="ao-priv-rec">Disk Save: OFF</span>
          <span class="pill ok" id="ao-priv-perm">Windows Mic: Checking</span>
        </div>
        <div class="row"><label>Microphone consent granted</label><input type="checkbox" id="ao-consent" checked /></div>

        <div class="note" style="font-weight:600;color:var(--cyan);margin-top:6px">ADVANCED</div>
        <div class="row"><label>Listener health</label><span class="pill ok" id="ao-health">healthy</span></div>
        <div class="row"><label>CPU / RAM usage</label><span class="note" id="ao-res-usage">—</span></div>
        <div class="row"><label>Wake / false-wake stats</label><span class="note" id="ao-wake-stats">—</span></div>
        <div class="status-msg" id="ao-err-log">Audio error log: clean.</div>
      </div>
    </details>

    <details id="sec-voice">
      <summary>{sec_voice}<div class="row-meta"><span class="row-title">Voice</span><span class="row-sub">Microphone, speech &amp; language</span></div>{_CHEVRON_SVG}</summary>
      <div class="sec-body">
        <div class="row"><label>Microphone listening</label><input type="checkbox" id="opt-listening" /></div>
        <div class="row"><label>Spoken replies (TTS)</label><input type="checkbox" id="opt-speak" /></div>
        <div class="row"><label>Hands-free mode</label><input type="checkbox" id="opt-hf" /></div>
        <div class="row"><label>Direct commands (no wake)</label><input type="checkbox" id="opt-direct" /></div>
        <div class="row"><label>Voice output</label><select id="opt-voice" style="width:190px"></select></div>
        <div class="row"><label>Microphone device</label><select id="opt-mic" style="width:190px"></select></div>
        <div class="row"><label>Language</label><select id="opt-lang" style="width:160px"><option value="en-IN">English (India)</option><option value="hi-IN">Hindi</option><option value="te-IN">Telugu</option><option value="en-US">English (US)</option></select></div>
      </div>
    </details>

    <details id="sec-security">
      <summary>{sec_sec}<div class="row-meta"><span class="row-title">Security</span><span class="row-sub">Approvals, emergency stop &amp; vault</span></div>{_CHEVRON_SVG}</summary>
      <div class="sec-body">
        <div class="row"><label>Local-Only privacy lock</label><input type="checkbox" id="opt-local-only" /></div>
        <div class="row"><label>Require approval for sensitive actions</label><input type="checkbox" id="opt-req-apr" checked /></div>
        <div class="row"><label>Emergency stop shortcut</label><span class="pill warn">2x Esc</span></div>
        <div class="row"><label>API secret protection</label><span class="pill ok">WinCred / DPAPI</span></div>
        <div class="note">Keys are never exposed to frontend JavaScript, screenshots, prompts, logs, or Git.</div>
      </div>
    </details>

  </div>
</div>
<script>
const post=(u,b={{}})=>fetch(u,{{method:"POST",headers:{{"Content-Type":"application/json"}},body:JSON.stringify(b)}}).then(r=>r.json()).catch(e=>({{ok:false,error:String(e)}}));
const $=id=>document.getElementById(id);
let apiData={{}};
let stateData={{}};

function applyMode(m){{document.body.classList.toggle("light-mode",m==="light");}}
function setMsg(txt,kind=""){{
  const el=$("api-msg");el.textContent=txt;
  el.style.color=kind==="err"?"#fecdd3":(kind==="ok"?"#a7f3d0":"");
}}
function renderCaps(caps){{
  const box=$("model-caps");box.innerHTML="";
  if(!caps)return;
  [["Text",caps.text],["Vision",caps.vision],["Tools",caps.tools],["Reasoning",caps.reasoning],["Stream",caps.streaming]].forEach(([k,v])=>{{
    const sp=document.createElement("span");
    sp.className="pill "+(v?"ok":"warn");
    sp.textContent=`${{k}}: ${{v?"Yes":"No"}}`;
    box.appendChild(sp);
  }});
  const tempEl=$("opt-temp");
  tempEl.disabled=caps.supports_temperature===false;
  $("temp-note").textContent=caps.supports_temperature===false?"Temperature not supported on this reasoning model.":"Supported on selected model.";
}}
async function loadApiStatus(){{
  const d=await fetch("/v1/chief/api/status").then(r=>r.json()).catch(()=>({{}}));
  apiData=d;
  const v=$("api-provider").value;
  const p=(d.providers||{{}})[v]||{{}};
  $("api-base-url").value=p.base_url||"https://api.deepseek.com";
  $("api-enabled").checked=p.enabled!==false;
  $("api-key-state").textContent=p.configured?`Saved (${{p.storage_backend}})`:"Not configured";
  const badge=$("api-status-badge");
  const stTxt=$("api-status-txt");
  badge.className="pill "+(p.configured?"ok":"warn");
  stTxt.textContent=p.configured?`Configured · ${{p.source}}`:"Key Needed";
  $("ai-provider-lbl").textContent=d.active_provider||v;
  $("ai-model-lbl").textContent=d.active_model||"";
  const tel=p.telemetry||{{}};
  $("ai-latency").textContent=tel.last_latency_ms?`${{tel.last_latency_ms}} ms`:"—";
  $("ai-usage").textContent=tel.total_tokens?`${{tel.total_tokens}} tokens (${{tel.requests}} req)`:"—";
  await loadModels(false);
}}
async function loadModels(live=false){{
  const v=$("api-provider").value;
  const url=`/v1/chief/api/models?provider=${{encodeURIComponent(v)}}&live=${{live?"1":"0"}}`;
  const d=await fetch(url).then(r=>r.json()).catch(()=>({{}}));
  const sel=$("api-model");sel.innerHTML="";
  const models=d.models||[];
  const active=(stateData.settings?.model||"").split(":")[1]||"deepseek-chat";
  models.forEach(m=>{{
    const opt=document.createElement("option");
    opt.value=m.model;
    opt.textContent=`${{m.model}} ${{m.vision?"[Vision]":"[Text]"}}`;
    opt.dataset.caps=JSON.stringify(m);
    if(m.model===active)opt.selected=true;
    sel.appendChild(opt);
  }});
  const cur=sel.options[sel.selectedIndex];
  if(cur&&cur.dataset.caps)renderCaps(JSON.parse(cur.dataset.caps));
}}
async function loadState(){{
  const s=await fetch("/v1/chief/state").then(r=>r.json()).catch(()=>({{}}));
  stateData=s;
  const st=s.settings||{{}};
  const mode=st.ui_mode||"dark";
  $("opt-ui-mode").value=mode;
  applyMode(mode);
  $("opt-widget").checked=st.widget!==false;
  $("opt-notifications").checked=st.notifications!==false;
  $("opt-anim-int").value=st.animation_intensity??0.85;
  $("opt-icon-style").value=st.icon_style||"glass_3d";
  $("opt-accent").value=st.accent||"selen-glass";
  $("opt-orb-size").value=st.orb_size||96;
  $("opt-glow").value=st.glow_intensity??0.85;
  $("opt-anim-spd").value=st.animation_speed??1.0;
  $("opt-ptr-color").value=st.pointer_color||"#79bfed";
  $("opt-ptr-fx").checked=st.pointer_click_effects!==false;
  $("opt-reduced").checked=!!st.reduced_motion;
  $("opt-temp").value=st.temperature??0.2;
  $("opt-stream").checked=st.streaming!==false;
  $("opt-mode").value=st.mode||"drive";
  $("opt-ptr-enabled").checked=st.pointer_enabled!==false;
  $("opt-screen-obs").checked=st.screen_observation!==false;
  $("opt-ptr-hl").checked=st.pointer_target_highlight!==false;
  $("opt-mouse-speed").value=st.mouse_speed||"balanced";
  $("opt-listening").checked=!!st.listening;
  $("opt-speak").checked=st.speak!==false;
  $("opt-hf").checked=!!st.hands_free;
  $("opt-direct").checked=!!st.direct_commands;
  $("opt-lang").value=st.voice_language||"en-IN";
  $("opt-local-only").checked=!!s.control_plane?.local_only;
  $("opt-req-apr").checked=st.require_approval_sensitive!==false;
  const cat=s.catalog||{{}};
  const fillSel=(el,items,cur)=>{{el.innerHTML="";(items||[]).forEach(x=>{{const o=document.createElement("option");o.value=x;o.textContent=x;if(x===cur)o.selected=true;el.appendChild(o);}});}};
  fillSel($("opt-voice"),cat.voices||[],st.voice);
  fillSel($("opt-mic"),["",...(cat.mics||[])],st.mic||"");
  fillSel($("ao-voice"),cat.voices||[],st.voice);
  fillSel($("ao-mic"),["",...(cat.mics||[])],st.mic||"");
  $("ao-start-min").checked=st.start_minimized!==false;
  $("ao-auto-hide").checked=st.auto_hide_orb!==false;
  $("ao-strict-wake").checked=st.strict_wake_only!==false;
  $("ao-speaker-guard").checked=st.speaker_echo_guard!==false;
  $("ao-indian-accent").checked=st.indian_accent_mode!==false;
  $("ao-enabled").checked=st.always_on_enabled!==false;
  $("ao-wake-phrase").value=st.wake_phrase||"Hey CHIEF";
  const tov=st.conversation_timeout_s??st.follow_up_s??15;
  $("ao-timeout").value=tov;$("ao-timeout-lbl").textContent=`${{tov}}s`;
  $("ao-sens").value=st.wake_sensitivity??0.65;
  $("ao-mute").checked=!!st.muted;
  $("ao-noise-rej").checked=st.noise_rejection!==false;
  $("ao-wake-engine").value=st.wake_engine||"local_whisper_vad";
  $("ao-stt-model").value=st.stt_model||"small.en";
  $("ao-lang").value=st.voice_language||"en-IN";
  const spd=st.speech_speed??1.0;
  $("ao-speed").value=spd;$("ao-speed-lbl").textContent=`${{Number(spd).toFixed(2)}}x`;
  $("ao-vol").value=st.tts_volume??0.95;
  $("ao-chime").checked=st.ack_chime!==false;
  $("ao-consent").checked=st.mic_consent_granted!==false;
  if(st.active_provider)$("api-provider").value=st.active_provider;
  await loadApiStatus();
  await loadAssistantStatus();
}}
async function loadAssistantStatus(){{
  const a=await fetch("/v1/chief/assistant/status").then(r=>r.json()).catch(()=>({{}}));
  if(!a.ok)return;
  const su=a.startup||{{}};
  $("ao-autostart").checked=!!su.enabled;
  $("opt-autostart").checked=!!su.enabled;
  const pr=a.privacy||{{}};
  $("ao-priv-local").textContent=pr.local_wake_detection?"Local Wake: ON":"Local Wake: OFF";
  $("ao-priv-cloud").textContent=`Standby Cloud: ${{pr.standby_cloud_bytes_sent||0}} B`;
  $("ao-priv-rec").textContent=`Disk Save: ${{pr.disk_recordings_saved||0}}`;
  const permOk=pr.windows_mic_permission?.allowed!==false;
  $("ao-priv-perm").className="pill "+(permOk?"ok":"err");
  $("ao-priv-perm").textContent=permOk?"Windows Mic: Allowed":"Windows Mic: Blocked";
  const sup=a.supervisor||{{}};
  $("ao-health").textContent=sup.overall||"healthy";
  $("ao-res-usage").textContent=`CPU ${{sup.process_cpu_pct??0}}% · RAM ${{sup.process_ram_mb??0}} MB`;
  const ws=a.wake_stats||{{}};
  $("ao-wake-stats").textContent=`Wakes: ${{ws.wake_triggers||0}} · Rejected: ${{(ws.false_wake_rejections||0)+(ws.tv_noise_rejected||0)}} · Dup: ${{ws.duplicate_suppressed||0}}`;
  const errs=sup.audio_errors||[];
  $("ao-err-log").textContent=errs.length?errs.slice(-3).map(e=>e.error).join(" | "):"Audio error log: clean.";
  const ap=a.accent_profile||{{}};
  const prompts=ap.calibration_prompts||[];
  const psel=$("ao-cal-prompt");
  if(psel&&prompts.length&&!psel.options.length){{
    prompts.forEach(p=>{{const o=document.createElement("option");o.value=p.text;o.textContent=p.text;psel.appendChild(o);}});
  }}
  const nCustom=Object.keys(ap.custom_corrections||{{}}).length;
  const nBuilt=ap.builtin_rules_count||0;
  const spkRej=a.speaker_guard?.rejected_speaker_frames||0;
  $("ao-accent-out").textContent=`Indian Accent Profile: ${{nBuilt}} built-in + ${{nCustom}} personal rules · Calibrations: ${{ap.calibration_count||0}} · Speaker frames blocked: ${{spkRej}}`;
}}
const saveSet=patch=>post("/v1/chief/settings",patch);
$("s-close").onclick=()=>window.close();
$("opt-ui-mode").onchange=()=>{{const m=$("opt-ui-mode").value;applyMode(m);saveSet({{ui_mode:m}});}};
$("opt-text-scale").onchange=()=>{{document.documentElement.style.fontSize=$("opt-text-scale").value;}};
$("opt-hi-contrast").onchange=()=>document.body.classList.toggle("high-contrast",$("opt-hi-contrast").checked);
$("api-provider").onchange=loadApiStatus;
$("api-model").onchange=async()=>{{
  const v=$("api-provider").value;
  const m=$("api-model").value;
  const cur=$("api-model").options[$("api-model").selectedIndex];
  if(cur&&cur.dataset.caps)renderCaps(JSON.parse(cur.dataset.caps));
  await saveSet({{active_provider:v,model:`${{v}}:${{m}}`}});
  $("ai-provider-lbl").textContent=v;
  $("ai-model-lbl").textContent=`${{v}}:${{m}}`;
  setMsg(`Switched active model to ${{v}}:${{m}}.`);
}};
$("btn-discover").onclick=async()=>{{setMsg("Checking available models...");await loadModels(true);setMsg("Model list refreshed.");}};
$("btn-set-default").onclick=async()=>{{const spec=`${{$("api-provider").value}}:${{$("api-model").value}}`;await saveSet({{default_model:spec,model:spec,active_provider:$("api-provider").value}});setMsg(`Default model set to ${{spec}}.`, "ok");}};
$("btn-key-eye").onclick=()=>{{const inp=$("api-key-input");const show=inp.type==="password";inp.type=show?"text":"password";$("btn-key-eye").textContent=show?"Hide":"Show";}};
$("btn-key-save").onclick=async()=>{{
  const k=$("api-key-input").value;const v=$("api-provider").value;
  const r=await post("/v1/chief/api/key",{{op:"save",provider:v,api_key:k,base_url:$("api-base-url").value.trim()}});
  if(r.ok){{$("api-key-input").value="";$("api-key-input").type="password";$("btn-key-eye").textContent="Show";setMsg("API key saved securely.", "ok");await loadApiStatus();}}
  else setMsg(r.error||"Failed to save API key.", "err");
}};
$("btn-key-replace").onclick=async()=>{{
  const k=$("api-key-input").value;const v=$("api-provider").value;
  setMsg("Validating new key before replacing...");
  const r=await post("/v1/chief/api/key",{{op:"replace",provider:v,api_key:k,base_url:$("api-base-url").value.trim(),model:$("api-model").value}});
  if(r.ok){{$("api-key-input").value="";$("api-key-input").type="password";$("btn-key-eye").textContent="Show";setMsg("Validated & replaced API key securely.", "ok");await loadApiStatus();}}
  else setMsg(r.error||"Validation failed; previous key preserved.", "err");
}};
$("btn-key-remove").onclick=async()=>{{const v=$("api-provider").value;const r=await post("/v1/chief/api/key",{{op:"remove",provider:v}});setMsg(r.message||r.error||"Done.", r.ok?"ok":"err");await loadApiStatus();}};
$("btn-api-test").onclick=async()=>{{
  const v=$("api-provider").value;setMsg("Testing API connection...");
  const r=await post("/v1/chief/api/test",{{provider:v,base_url:$("api-base-url").value.trim(),model:$("api-model").value,api_key:$("api-key-input").value.trim()}});
  if(r.ok)setMsg(`Connected (${{r.latency_ms}} ms). Model '${{r.active_model}}' ready.`, "ok");
  else setMsg(r.error||"Connection test failed.", "err");
  if(r.status==="model_unavailable"||(r.available_models&&r.available_models.length)){{
    await loadModels(true);
    if(r.suggested_model){{
      const sel=$("api-model");
      for(const o of sel.options){{if(o.value===r.suggested_model){{sel.value=r.suggested_model;break;}}}}
      const cur=sel.options[sel.selectedIndex];
      if(cur&&cur.dataset.caps)renderCaps(JSON.parse(cur.dataset.caps));
    }}
  }}else{{
    await loadApiStatus();
  }}
}};
$("api-enabled").onchange=()=>saveSet({{enabled_providers:{{...(stateData.settings?.enabled_providers||{{}}),[$("api-provider").value]:$("api-enabled").checked}}}});
$("opt-autostart").onchange=()=>post("/v1/chief/autostart",{{enabled:$("opt-autostart").checked}});
$("opt-widget").onchange=()=>saveSet({{widget:$("opt-widget").checked}});
$("opt-notifications").onchange=()=>saveSet({{notifications:$("opt-notifications").checked}});
$("opt-anim-int").onchange=()=>saveSet({{animation_intensity:parseFloat($("opt-anim-int").value)}});
$("btn-reset-pos").onclick=()=>saveSet({{widget_pos:null}});
$("opt-icon-style").onchange=()=>saveSet({{icon_style:$("opt-icon-style").value}});
$("opt-accent").onchange=()=>saveSet({{accent:$("opt-accent").value}});
$("opt-orb-size").onchange=()=>saveSet({{orb_size:parseInt($("opt-orb-size").value,10)}});
$("opt-glow").onchange=()=>saveSet({{glow_intensity:parseFloat($("opt-glow").value)}});
$("opt-anim-spd").onchange=()=>saveSet({{animation_speed:parseFloat($("opt-anim-spd").value)}});
$("opt-ptr-color").onchange=()=>post("/v1/chief/pointer",{{color:$("opt-ptr-color").value}});
$("opt-ptr-fx").onchange=()=>post("/v1/chief/pointer",{{click_effects:$("opt-ptr-fx").checked}});
$("opt-reduced").onchange=()=>{{saveSet({{reduced_motion:$("opt-reduced").checked}});post("/v1/chief/pointer",{{reduced_motion:$("opt-reduced").checked}});}};
$("opt-temp").onchange=()=>saveSet({{temperature:parseFloat($("opt-temp").value)}});
$("opt-stream").onchange=()=>saveSet({{streaming:$("opt-stream").checked}});
$("opt-mode").onchange=()=>saveSet({{mode:$("opt-mode").value}});
$("opt-ptr-enabled").onchange=()=>post("/v1/chief/pointer",{{enabled:$("opt-ptr-enabled").checked}});
$("opt-ptr-hl").onchange=()=>post("/v1/chief/pointer",{{target_highlight:$("opt-ptr-hl").checked}});
$("opt-screen-obs").onchange=()=>saveSet({{screen_observation:$("opt-screen-obs").checked}});
$("opt-mouse-speed").onchange=()=>saveSet({{mouse_speed:$("opt-mouse-speed").value}});
$("perm-ui").onchange=()=>post("/v1/chief/permissions",{{scope:"control_ui",grant:$("perm-ui").checked}});
$("perm-files").onchange=()=>post("/v1/chief/permissions",{{scope:"write_files",grant:$("perm-files").checked}});
$("btn-restore-cursor").onclick=async()=>{{await post("/v1/chief/pointer",{{op:"restore_cursor"}});$("opt-ptr-enabled").checked=false;setMsg("Normal Windows cursor restored.");}};
$("opt-listening").onchange=()=>saveSet({{listening:$("opt-listening").checked}});
$("opt-speak").onchange=()=>saveSet({{speak:$("opt-speak").checked}});
$("opt-hf").onchange=()=>saveSet({{hands_free:$("opt-hf").checked}});
$("opt-direct").onchange=()=>saveSet({{direct_commands:$("opt-direct").checked}});
$("opt-voice").onchange=()=>saveSet({{voice:$("opt-voice").value}});
$("opt-mic").onchange=()=>saveSet({{mic:$("opt-mic").value}});
$("opt-lang").onchange=()=>saveSet({{voice_language:$("opt-lang").value}});
$("opt-local-only").onchange=()=>saveSet({{local_only:$("opt-local-only").checked}});
$("opt-req-apr").onchange=()=>saveSet({{require_approval_sensitive:$("opt-req-apr").checked}});
$("ao-autostart").onchange=async()=>{{await post("/v1/chief/assistant/startup",{{enabled:$("ao-autostart").checked,start_minimized:$("ao-start-min").checked}});await loadAssistantStatus();}};
$("ao-start-min").onchange=()=>saveSet({{start_minimized:$("ao-start-min").checked}});
$("ao-auto-hide").onchange=()=>saveSet({{auto_hide_orb:$("ao-auto-hide").checked}});
$("ao-strict-wake").onchange=()=>saveSet({{strict_wake_only:$("ao-strict-wake").checked}});
$("ao-speaker-guard").onchange=()=>saveSet({{speaker_echo_guard:$("ao-speaker-guard").checked}});
$("ao-indian-accent").onchange=()=>saveSet({{indian_accent_mode:$("ao-indian-accent").checked}});
$("ao-enabled").onchange=()=>saveSet({{always_on_enabled:$("ao-enabled").checked}});
$("ao-wake-phrase").onchange=()=>saveSet({{wake_phrase:$("ao-wake-phrase").value.trim()||"Hey CHIEF"}});
$("ao-timeout").onchange=()=>{{const v=parseFloat($("ao-timeout").value);$("ao-timeout-lbl").textContent=`${{v}}s`;saveSet({{conversation_timeout_s:v,follow_up_s:v}});}};
$("ao-mic").onchange=()=>saveSet({{mic:$("ao-mic").value}});
$("ao-sens").onchange=()=>saveSet({{wake_sensitivity:parseFloat($("ao-sens").value)}});
$("ao-mute").onchange=async()=>{{await post("/v1/chief/assistant/mute",{{muted:$("ao-mute").checked}});await loadAssistantStatus();}};
$("ao-noise-rej").onchange=()=>saveSet({{noise_rejection:$("ao-noise-rej").checked}});
$("ao-wake-engine").onchange=()=>saveSet({{wake_engine:$("ao-wake-engine").value}});
$("ao-stt-model").onchange=()=>saveSet({{stt_model:$("ao-stt-model").value}});
$("ao-lang").onchange=()=>saveSet({{voice_language:$("ao-lang").value}});
$("ao-voice").onchange=()=>saveSet({{voice:$("ao-voice").value}});
$("ao-speed").onchange=()=>{{const v=parseFloat($("ao-speed").value);$("ao-speed-lbl").textContent=`${{v.toFixed(2)}}x`;saveSet({{speech_speed:v}});}};
$("ao-vol").onchange=()=>saveSet({{tts_volume:parseFloat($("ao-vol").value)}});
$("ao-chime").onchange=()=>saveSet({{ack_chime:$("ao-chime").checked}});
$("ao-consent").onchange=()=>saveSet({{mic_consent_granted:$("ao-consent").checked}});
$("btn-ao-mic-test").onclick=async()=>{{
  $("ao-mic-test-out").textContent="Sampling 1s microphone audio in memory...";
  const r=await post("/v1/chief/assistant/mic_test",{{mic:$("ao-mic").value,duration_s:1.0}});
  $("ao-mic-test-out").textContent=r.ok?`${{r.device_name}} · RMS ${{r.rms}} · Peak ${{r.peak}} (${{r.verdict}})`:(r.error||"Mic test failed.");
}};
$("btn-ao-train-accent").onclick=async()=>{{
  const prompt=$("ao-cal-prompt").value||"Hey Chief, play Zaalima song on YouTube";
  $("ao-accent-out").textContent=`Speak now: "${{prompt}}"`;
  const r=await post("/v1/chief/assistant/train_accent",{{prompt}});
  if(r.ok){{
    const learned=Object.entries(r.learned||{{}}).map(([k,v])=>`${{k}}->${{v}}`).join(", ");
    $("ao-accent-out").textContent=`Heard: "${{r.heard}}" · Match ${{Math.round((r.similarity||0)*100)}}%${{learned?" · Learned: "+learned:" · Exact match!"}}`;
    await loadAssistantStatus();
  }}else{{
    $("ao-accent-out").textContent=r.error||"Calibration failed.";
  }}
}};
$("btn-ao-add-corr").onclick=async()=>{{
  const heard=$("ao-corr-heard").value.trim();
  const intended=$("ao-corr-intended").value.trim();
  const r=await post("/v1/chief/assistant/accent_correction",{{op:"add",heard,intended}});
  if(r.ok){{$("ao-corr-heard").value="";$("ao-corr-intended").value="";$("ao-accent-out").textContent=`Learned: "${{r.heard}}" -> "${{r.intended}}"`;await loadAssistantStatus();}}
  else $("ao-accent-out").textContent=r.error||"Provide both heard and intended words.";
}};
loadState();
</script>
</body>
</html>
"""


MENU_HTML: str = _build_menu_html()
SETTINGS_HTML: str = _build_settings_html()
