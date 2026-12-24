"""
JMAK — app.py  (entry point + web server + UI)
==============================================
Run this file. It wires ``tools.py`` and ``brain.py`` together, serves the
web UI, and keeps every public name importable from ``app`` exactly as before.

Usage:
    python3 app.py                          # web UI
    python3 app.py --headless --input "..."
    python3 app.py --selftest
    python3 app.py --port 8791
"""
from __future__ import annotations

import os, sys, re, json, time, uuid, queue, shlex, shutil, signal, socket
import base64, hashlib, threading, subprocess, tempfile, argparse, platform

# Windows: pythonw has no console, so every console child (powershell, tasklist,
# pip, winget, shutdown ...) would pop its own black window.  CREATE_NO_WINDOW stops it.
_NW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

# Windows belt-and-braces: ANY subprocess.Popen() that does not pass its own
# creationflags gets CREATE_NO_WINDOW.  JMAK runs under pythonw (no console), so
# without this every console child — the 4 MCP stdio servers first of all —
# allocates its own console and Windows Terminal pops a window for each one.
if os.name == "nt" and _NW and not getattr(subprocess.Popen, "_jmak_nowindow", False):
    _jmak_orig_popen = subprocess.Popen

    class _JmakPopen(_jmak_orig_popen):          # subclass keeps isinstance() true
        _jmak_nowindow = True

        def __init__(self, *args, **kwargs):
            kwargs.setdefault("creationflags", _NW)
            super().__init__(*args, **kwargs)

    subprocess.Popen = _JmakPopen
import logging, webbrowser, textwrap
from datetime import datetime, timedelta
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from typing import Optional, Any

import voice as _voice
from tools import *      # noqa: F401,F403  (re-export the old module surface)
from brain import *      # noqa: F401,F403  (re-export the old module surface)
import tools, brain, voice
_PROVIDER_OVERRIDE_FIELDS = tools.PROVIDER_OVERRIDE_FIELDS   # reasoning_tool_guard
_PROVIDER_PRESETS = tools._PROVIDER_PRESETS
_REASONING_TOOL_MODES = tools.REASONING_TOOL_MODES
import ptt as _ptt           # hold-to-talk (push-to-talk) engine — native STT + global key
import strategy              # Strategy Mode + journal (JMAK 2.4 port)
import desk                  # Trading desk: signals · risk · profit target
import mt5auto               # MetaTrader 5 MCP: auto-install · detect · connect
import tradersbot            # Traders Bot: the OFFLINE signal engine (no AI, no tokens)
import botscript             # the scanner script JMAK writes for the user's strategy
import profiles              # user profiles + full backup / restore
import selfrepair            # self diagnosis & repair
from tools import _encode_image, _short_args

WEB_HTML = r'''<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover,user-scalable=no">
<meta name="theme-color" content="#212121">
<title>JMAK 3 — AI Desktop Agent</title>
<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
<script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>
<style>
:root{
  /* ── surfaces ── */
  --bg:#212121; --sidebar:#171717; --sidebar2:#242424;
  --panel:#2a2a2a; --panel2:#343434;
  --surface:#1f1f1f; --surface2:#2a2a2a; --surface3:#2f2f2f; --surface4:#3b3b3b;
  --surface-deep:#1c1c1c; --composer-bg:#303030; --sess-active:#2c2c2c;
  --hover:#3a3a3a; --edge:#000; --header-bg:rgba(33,33,33,.86); --bg-fade:rgba(33,33,33,0);
  /* ── lines ── */
  --border:#3d3d3d; --border2:#4d4d4d; --hairline:#2b2b2b;
  /* ── text ── */
  --text:#ececec; --text2:#c9c9c9; --dim:#a3a3a3; --dim2:#8b8b8b;
  --dim3:#6b6b6b; --dim4:#5c5c5c;
  /* ── brand ── */
  --primary:#4d6bfe; --accent:#8b7cf6;
  --success:#10a37f; --warning:#f0a020; --danger:#ef4444; --info:#38bdf8;
  /* ── status tints ── */
  --ok-bg:#0f3f2a; --ok-bg2:#1b3d27; --ok-line:#2c4a3c; --ok-fg:#6ee7b7;
  --bad-bg:#2b1616; --bad-line:#5a2424; --bad-fg:#fca5a5;
  --warn-bg:#3d1d06; --warn-fg:#fdba74;
  --tint-bg:#16224e; --tint-fg:#93b4fd;
  /* ── effects ── */
  --shadow:rgba(0,0,0,.28); --shadow2:rgba(0,0,0,.42);
  --scrim:rgba(0,0,0,.66); --scrim-soft:rgba(0,0,0,.65);
  --brand-grad:linear-gradient(135deg,#8ea2ff,#c4b5fd 55%,#7dd3fc);
  --mono:'SF Mono','Menlo','Consolas',monospace;
  --sbw:272px;
}

/* ══════════════════ LIGHT THEME ══════════════════ */
body.light{
  --bg:#f6f7fb; --sidebar:#ffffff; --sidebar2:#f1f3f8;
  --panel:#eef0f6; --panel2:#e6e9f1;
  --surface:#ffffff; --surface2:#f4f5f9; --surface3:#eceef4; --surface4:#e3e6ee;
  --surface-deep:#f4f5f9; --composer-bg:#ffffff; --sess-active:#e7ecfa;
  --hover:#eaedf5; --edge:#dfe3ec; --header-bg:rgba(255,255,255,.88);
  --bg-fade:rgba(246,247,251,0);
  --border:#d8dce6; --border2:#c2c8d6; --hairline:#e7eaf2;
  --text:#14161c; --text2:#3c4250; --dim:#5a6172; --dim2:#6b7280;
  --dim3:#8890a0; --dim4:#a2a9b6;
  --primary:#3a56e0; --accent:#7259e8;
  --success:#0d8f6f; --warning:#c97a06; --danger:#d73030; --info:#0b8ec4;
  --ok-bg:#e2f7ec; --ok-bg2:#d3f2e2; --ok-line:#b4e5cd; --ok-fg:#0a7a5c;
  --bad-bg:#fdeceb; --bad-line:#f6c9c6; --bad-fg:#c22b2b;
  --warn-bg:#fef2e2; --warn-fg:#a85c05;
  --tint-bg:#e8ecfd; --tint-fg:#2f49c4;
  --shadow:rgba(20,30,60,.10); --shadow2:rgba(20,30,60,.16);
  --scrim:rgba(24,32,56,.34); --scrim-soft:rgba(24,32,56,.30);
  --brand-grad:linear-gradient(135deg,#3a56e0,#7259e8 55%,#0b8ec4);
}
body.light #brand h1{ background:var(--brand-grad);
  -webkit-background-clip:text; background-clip:text; -webkit-text-fill-color:transparent; }
body.light #composer{ box-shadow:0 2px 12px var(--shadow); }
body.light #composer:focus-within{ box-shadow:0 3px 18px var(--shadow2); }
body.light .modal{ box-shadow:0 24px 60px rgba(24,32,56,.22); }
body.light #sidebar{ box-shadow:none; }
body.light #toast{ box-shadow:0 8px 26px rgba(24,32,56,.18); }
body.light .msg.user{ box-shadow:0 1px 0 rgba(20,30,60,.06); }
body.light #chat:empty::before{ color:var(--dim4); }
*{ box-sizing:border-box; -webkit-tap-highlight-color:transparent; }
html,body{ margin:0; padding:0; height:100%; background:var(--bg); color:var(--text);
  font-family:system-ui,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',sans-serif;
  font-size:14px; overflow:hidden; }
body{ display:flex; }

/* ══════════════════ APP SHELL ══════════════════ */
#app{ display:flex; width:100%; height:100%; min-width:0; }

/* ─────────────── SIDEBAR ─────────────── */
#sidebar{
  width:var(--sbw); flex:0 0 var(--sbw); height:100%;
  background:var(--sidebar); display:flex; flex-direction:column;
  border-right:1px solid var(--edge);
  transition:margin-left .22s ease;
}
body.side-closed #sidebar{ margin-left:calc(-1 * var(--sbw)); }
#side-head{ display:flex; align-items:center; gap:8px; padding:14px 12px 6px; }
#brand{ display:flex; flex-direction:column; line-height:1.05; min-width:0; }
#brand h1{ margin:0; font-size:19px; font-weight:800; letter-spacing:.12em;
  background:linear-gradient(135deg,#8ea2ff,#c4b5fd 55%,#7dd3fc);
  -webkit-background-clip:text; background-clip:text; -webkit-text-fill-color:transparent; }
#brand small{ font-size:9px; letter-spacing:.14em; color:var(--dim2); margin-top:2px; }
#side-close{ display:none; }
#new-chat{
  margin:10px 12px 12px; padding:10px 12px; border-radius:12px; cursor:pointer;
  background:transparent; border:1px solid var(--border); color:var(--text);
  display:flex; align-items:center; gap:9px; font-size:13.5px; font-weight:600;
  font-family:inherit; transition:background .15s,border-color .15s;
}
#new-chat:hover{ background:var(--sidebar2); border-color:var(--border2); }
#new-chat span{ font-size:15px; line-height:1; }
#side-scroll{ flex:1; overflow-y:auto; min-height:0; padding:0 8px 8px; }
#side-label{ font-size:10.5px; letter-spacing:.1em; text-transform:uppercase;
  color:var(--dim2); padding:6px 6px 6px; font-weight:700; }
#session-list{ display:flex; flex-direction:column; gap:2px; }
.sess{ display:flex; align-items:center; gap:8px; padding:9px 10px; border-radius:10px;
  cursor:pointer; font-size:13.5px; color:var(--text); transition:background .12s; }
.sess:hover{ background:var(--sidebar2); }
.sess.active{ background:var(--sess-active); }
.sess .t{ flex:1; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.sess .n{ font-size:10.5px; color:var(--dim2); flex-shrink:0; }
#session-bar{ display:flex; gap:6px; align-items:center; padding:8px 4px 2px; }
#session-select{ display:none; }
#session-bar button{ flex:1; background:transparent; color:var(--dim);
  border:1px solid var(--border); border-radius:9px; padding:6px 8px;
  font-size:11.5px; cursor:pointer; font-family:inherit; white-space:nowrap; }
#session-bar button:hover{ background:var(--sidebar2); color:var(--text); }

/* nav + status at the bottom of the sidebar */
#side-foot{ padding:6px 8px 10px; border-top:1px solid var(--hairline); background:var(--sidebar); }
#actions{ display:flex; flex-direction:column; gap:1px; margin-bottom:6px; }
#actions button{
  display:flex; align-items:center; gap:10px; width:100%;
  background:transparent; border:none; color:var(--text);
  padding:9px 10px; border-radius:10px; font-size:13px; cursor:pointer;
  font-family:inherit; text-align:left; transition:background .12s;
}
#actions button:hover{ background:var(--sidebar2); }
#actions button .ic{ width:18px; text-align:center; font-size:14px; flex-shrink:0; }
#device-bar{
  display:flex; flex-wrap:wrap; align-items:center; gap:6px;
  padding:9px 10px; border-radius:12px; background:var(--sidebar2);
  border:1px solid var(--hairline); cursor:pointer; font-size:11px; color:var(--dim);
}
#device-bar:hover{ border-color:var(--border2); }
.db-row1{ display:flex; align-items:center; gap:5px; width:100%; flex-wrap:wrap; }
.db-row2{ display:flex; align-items:center; gap:6px; width:100%; min-width:0; }
#mode-badge{ padding:2px 7px; border-radius:6px; font-weight:700; font-size:9.5px;
  letter-spacing:.06em; text-transform:uppercase; background:var(--border); color:var(--dim); }
#mode-badge.root{ background:var(--ok-bg); color:var(--ok-fg); }
#mode-badge.native{ background:var(--ok-bg); color:var(--ok-fg); }
#mode-badge.none{ background:var(--bad-bg); color:var(--bad-fg); }
#device-info{ flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis;
  white-space:nowrap; font-size:11px; color:var(--dim); }
#device-bar .conn-cta{ margin-left:auto; color:var(--primary2,#6e85ff);
  font-weight:700; font-size:11px; white-space:nowrap; }
#token-meter{ font-family:var(--mono); font-size:10.5px; color:var(--info);
  white-space:nowrap; padding:2px 7px; border-radius:6px; background:var(--surface3); }
#strict-badge{ padding:2px 7px; border-radius:6px; font-weight:700; font-size:9.5px;
  letter-spacing:.06em; background:var(--warn-bg); color:var(--warn-fg); display:none; }
#strat-badge{ padding:2px 7px; border-radius:6px; font-weight:700; font-size:9.5px;
  letter-spacing:.06em; background:var(--tint-bg); color:var(--tint-fg); display:none; cursor:pointer; }

/* ─────────────── MAIN COLUMN ─────────────── */
#main{ flex:1; min-width:0; height:100%; display:flex; flex-direction:column;
  background:var(--bg); position:relative; }

#header{ display:flex; align-items:center; gap:10px; padding:9px 14px;
  background:var(--header-bg); backdrop-filter:blur(10px);
  border-bottom:1px solid var(--hairline); flex-shrink:0; z-index:5; }
#menu-btn{ display:none; background:transparent; border:none; color:var(--text);
  font-size:17px; width:34px; height:34px; border-radius:9px; cursor:pointer; }
#menu-btn:hover{ background:var(--panel); }
#header-title{ display:flex; align-items:center; gap:9px; min-width:0; font-size:14px;
  font-weight:600; color:var(--text); }
#header-title .dot{ width:20px; height:20px; border-radius:50%; flex-shrink:0;
  background:linear-gradient(135deg,var(--primary),var(--accent));
  display:grid; place-items:center; font-size:10px; font-weight:800; color:#fff; }
#header-title .t{ overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
#header-spacer{ flex:1; }
#header-new{ display:none; background:transparent; border:1px solid var(--border);
  color:var(--text); border-radius:10px; padding:6px 11px; font-size:12.5px;
  cursor:pointer; font-family:inherit; }

/* ── chat stream ── */
#chat{ flex:1; overflow-y:auto; display:flex; flex-direction:column; gap:16px;
  padding:26px max(22px,calc(50% - 380px)) 10px;
  scroll-behavior:smooth; }
#chat::-webkit-scrollbar{ width:9px; }
#chat::-webkit-scrollbar-thumb{ background:var(--border); border-radius:9px; border:2px solid var(--bg); }
#chat::-webkit-scrollbar-track{ background:transparent; }
#chat:empty::before{
  content:'What can JMAK do for you?';
  margin:auto; color:var(--dim4); font-size:22px; font-weight:600; letter-spacing:-.01em;
  text-align:center; user-select:none; pointer-events:none;
}
.msg{ word-wrap:break-word; white-space:pre-wrap; line-height:1.62; font-size:14.5px;
  animation:slideIn .18s ease-out; max-width:100%; }
@keyframes slideIn{ from{opacity:0; transform:translateY(5px);} to{opacity:1; transform:translateY(0);} }

/* user — right aligned pill (ChatGPT) */
.msg.user{ align-self:flex-end; background:var(--surface3); color:var(--text);
  padding:10px 16px; border-radius:20px 20px 6px 20px; max-width:78%;
  box-shadow:0 1px 0 rgba(0,0,0,.15); }
/* agent — avatar + clean text (Claude / DeepSeek) */
.msg.agent{ align-self:flex-start; display:flex; gap:12px; align-items:flex-start;
  max-width:100%; padding:2px 0; }
.msg.agent::before{
  content:'N'; flex:0 0 28px; width:28px; height:28px; border-radius:50%;
  display:grid; place-items:center; font-size:12.5px; font-weight:800; color:#fff;
  background:linear-gradient(135deg,var(--primary),var(--accent)); margin-top:1px;
  box-shadow:0 0 0 1px rgba(255,255,255,.06);
}
/* tool calls / steps */
.msg.tool{ align-self:flex-start; font-family:var(--mono); font-size:11.5px;
  color:var(--dim); padding:3px 12px; border-left:2px solid var(--border);
  max-width:92%; white-space:pre-wrap; }
.msg.tool.ok{ color:var(--ok-fg); border-left-color:var(--success); }
.msg.tool.fail{ color:var(--bad-fg); border-left-color:var(--danger); }
.msg.phase{ align-self:center; font-size:11.5px; color:var(--dim2);
  padding:2px 12px; letter-spacing:.02em; }
.msg.error{ align-self:stretch; color:var(--bad-fg); background:var(--bad-bg);
  padding:11px 14px; border-radius:12px; border:1px solid var(--bad-line); font-size:12.5px; }
.msg.subagent{ align-self:stretch; font-size:12.5px; padding:10px 13px;
  border-left:3px solid var(--info); background:var(--surface-deep); border-radius:0 12px 12px 0; }
.msg.subagent .role{ font-weight:700; color:var(--info); font-size:11.5px;
  letter-spacing:.02em; }
.msg.visual{ align-self:stretch; padding:14px; background:var(--surface-deep);
  border-radius:14px; border:1px solid var(--surface3); max-width:100%; }
.msg.visual h4{ margin:0 0 10px; font-size:11px; color:var(--dim2);
  font-weight:700; text-transform:uppercase; letter-spacing:.08em; }
.msg.visual canvas{ max-width:100%; height:auto; }
.msg.visual iframe{ width:100%; border:1px solid var(--border); border-radius:10px; }
.msg.visual .mermaid{ background:#fff; padding:12px; border-radius:10px; }

/* ── continue bar ── */
#continue-bar{ display:none; padding:0 max(22px,calc(50% - 380px)) 8px; flex-shrink:0; }
#continue-bar.show{ display:block; }
#continue-btn{ width:100%; padding:11px; border:1px solid var(--ok-line); cursor:pointer;
  background:var(--ok-bg); color:var(--ok-fg); border-radius:14px; font-size:13px;
  font-weight:700; font-family:inherit; transition:background .15s; }
#continue-btn:hover{ background:var(--ok-bg2); }

/* ── composer ── */
#input-area{ flex-shrink:0; padding:6px max(22px,calc(50% - 380px)) 14px;
  background:linear-gradient(to top,var(--bg) 72%,var(--bg-fade)); }
#composer{ background:var(--composer-bg); border:1px solid var(--border); border-radius:26px;
  padding:10px 12px 8px; transition:border-color .15s,box-shadow .15s;
  box-shadow:0 2px 12px var(--shadow); }
#composer:focus-within{ border-color:var(--border2); box-shadow:0 3px 18px var(--shadow2); }
#attachment-chips{ display:flex; gap:6px; flex-wrap:wrap; }
#attachment-chips:not(:empty){ margin-bottom:8px; }
.att-chip{ background:var(--surface4); padding:4px 9px; border-radius:11px; font-size:11.5px;
  display:flex; align-items:center; gap:5px; max-width:220px; color:var(--text2); }
.att-chip button{ background:none; border:none; color:var(--bad-fg); cursor:pointer;
  font-size:14px; padding:0 2px; line-height:1; }
.att-chip span{ overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
#input{ width:100%; background:transparent; color:var(--text); border:none;
  outline:none; resize:none; font-family:inherit; font-size:14.5px; line-height:1.5;
  min-height:26px; max-height:180px; padding:4px 6px 6px; }
#input::placeholder{ color:#8b8b8b; }
#composer-row{ display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
#input-top{ display:flex; gap:7px; align-items:center; flex:1 1 auto; min-width:0; }
#agent-select{ background:transparent; color:var(--dim); border:1px solid var(--border2);
  border-radius:16px; padding:5px 10px; font-size:12px; font-family:inherit;
  cursor:pointer; max-width:190px; outline:none; }
#agent-select:hover{ background:var(--hover); color:var(--text); }
#long-term-label{ display:flex; align-items:center; gap:5px; font-size:11.5px;
  color:var(--dim); white-space:nowrap; cursor:pointer; user-select:none; }
#long-term-label input{ accent-color:var(--primary); width:14px; height:14px; }
#input-bottom{ display:flex; gap:6px; align-items:center; justify-content:flex-end;
  flex:0 0 auto; }
#attach-btn,#mic-btn,#speak-btn{
  background:transparent; border:none; color:var(--text2); width:34px; height:34px;
  border-radius:50%; font-size:16px; cursor:pointer; display:grid; place-items:center;
  transition:background .14s,color .14s; }
#attach-btn:hover,#mic-btn:hover,#speak-btn:hover{ background:var(--border2); color:#fff; }
#ptt-btn{ background:transparent; border:1px solid var(--border2); color:var(--text2);
  height:34px; padding:0 12px; border-radius:17px; font-size:12px; font-weight:600;
  font-family:inherit; cursor:pointer; white-space:nowrap; display:none;
  align-items:center; gap:6px; user-select:none; -webkit-user-select:none;
  -webkit-touch-callout:none; touch-action:none; transition:all .14s; }
#ptt-btn:hover{ border-color:var(--primary); color:#cfd8ff; }
#ptt-btn.armed{ border-color:#4a5cd0; color:#b9c4ff; }
#ptt-btn.on{ background:var(--danger); border-color:var(--danger); color:#fff;
  animation:vpulse 1.1s ease-in-out infinite; }
#mic-btn.voice-on{ background:var(--danger); color:#fff;
  animation:vpulse 1.1s ease-in-out infinite; }
#speak-btn.voice-on{ background:var(--primary); color:#fff; }
@keyframes vpulse{ 0%,100%{ box-shadow:0 0 0 0 rgba(239,68,68,.55); }
  50%{ box-shadow:0 0 0 7px rgba(239,68,68,0); } }
#send{ background:var(--text); color:var(--bg); border:none; width:34px; height:34px;
  border-radius:50%; font-size:16px; font-weight:800; cursor:pointer;
  display:grid; place-items:center; transition:opacity .15s,transform .1s;
  font-family:inherit; padding:0; }
#send:hover:not(:disabled){ transform:scale(1.06); }
#send:disabled{ opacity:.35; cursor:not-allowed; }
#stop{ display:none; background:var(--text); color:var(--bg); border:none; width:34px; height:34px;
  border-radius:50%; font-size:14px; cursor:pointer; place-items:center;
  padding:0; }
#footnote{ text-align:center; font-size:10.5px; color:var(--dim3); padding-top:8px; }

/* ══════════════════ MODALS (Claude-style sheet) ══════════════════ */
.modal-bg{ position:fixed; inset:0; background:var(--scrim); backdrop-filter:blur(3px);
  display:flex; align-items:center; justify-content:center; z-index:1000; padding:16px;
  animation:fadeIn .14s ease-out; }
@keyframes fadeIn{ from{opacity:0;} to{opacity:1;} }
.modal{ background:var(--surface); border:1px solid var(--border); border-radius:18px; padding:22px;
  max-width:560px; width:100%; max-height:86vh; overflow-y:auto;
  box-shadow:0 24px 70px var(--scrim-soft); animation:popIn .16s ease-out; }
@keyframes popIn{ from{opacity:0; transform:translateY(10px) scale(.985);}
  to{opacity:1; transform:translateY(0) scale(1);} }
.modal::-webkit-scrollbar{ width:9px; }
.modal::-webkit-scrollbar-thumb{ background:var(--border); border-radius:9px; }
.modal h3{ margin:0 0 18px; font-size:18px; font-weight:700; letter-spacing:-.01em; }
.modal h4{ margin:22px 0 12px; font-size:11px; color:var(--dim2);
  text-transform:uppercase; letter-spacing:.1em; font-weight:700;
  padding-bottom:8px; border-bottom:1px solid var(--hairline); }
.modal p{ margin:0 0 16px; font-size:14px; line-height:1.6;
  white-space:pre-wrap; word-break:break-word; color:var(--dim); }
.modal label{ display:block; font-size:12.5px; color:var(--text2); margin-bottom:7px;
  font-weight:500; }
.modal label.check{ display:flex; align-items:flex-start; gap:10px;
  color:var(--text); font-size:13.5px; margin-bottom:12px; cursor:pointer;
  line-height:1.45; }
.modal input[type=checkbox]{ width:16px; height:16px; accent-color:var(--primary);
  flex-shrink:0; margin-top:1px; }
.modal input[type=text],.modal input[type=password],.modal input[type=number],
.modal textarea,.modal select{
  width:100%; background:var(--surface2); color:var(--text); border:1px solid var(--border);
  border-radius:11px; padding:10px 12px; font-family:inherit; font-size:13px;
  margin-bottom:13px; outline:none; transition:border-color .14s; }
.modal input:focus,.modal textarea:focus,.modal select:focus{ border-color:var(--primary); }
.modal textarea{ min-height:130px; resize:vertical; font-family:var(--mono); font-size:12px; }
.modal input[type=range]{ width:100%; margin-bottom:14px; accent-color:var(--primary); }
.modal table{ width:100%; font-size:12.5px; border-collapse:collapse; }
.modal table th{ text-align:left; padding:9px 6px; border-bottom:1px solid var(--border);
  color:var(--dim2); font-weight:700; font-size:10.5px; text-transform:uppercase;
  letter-spacing:.06em; }
.modal table td{ padding:9px 6px; border-bottom:1px solid var(--hairline); }
.modal-buttons{ display:flex; gap:9px; justify-content:flex-end; flex-wrap:wrap;
  margin-top:22px; }
.modal-buttons button{ padding:10px 20px; border-radius:11px; border:none;
  font-size:13.5px; font-weight:600; cursor:pointer; font-family:inherit;
  transition:opacity .14s,background .14s; }
.btn-primary{ background:var(--text); color:var(--bg); }
.btn-primary:hover{ opacity:.88; }
.btn-secondary{ background:var(--surface3); color:var(--text); border:1px solid var(--border2); }
.btn-secondary:hover{ background:var(--hover); }
.btn-danger{ background:var(--danger); color:#fff; }
.btn-danger:hover{ opacity:.9; }
.btn-sm{ padding:5px 11px !important; font-size:11.5px !important; }

/* connection / setup */
#conn-steps{ margin:10px 0 14px; padding-left:20px; font-size:13px; line-height:1.65;
  color:var(--text); }
#conn-steps li{ margin-bottom:3px; }
#conn-steps code{ background:var(--surface3); padding:1px 6px; border-radius:5px;
  font-family:var(--mono); font-size:11px; }
.conn-row{ display:flex; gap:7px; align-items:center; margin-bottom:9px; }
.conn-row input{ margin:0; }
.conn-row input[type=number]{ flex:1; min-width:0; margin-bottom:0; }
.conn-row .btn-primary,.conn-row .btn-secondary{ padding:8px 14px; border-radius:10px;
  border:none; font-size:12.5px; font-weight:600; cursor:pointer; white-space:nowrap;
  font-family:inherit; }
.conn-status{ font-size:12.5px; margin:5px 0 11px; min-height:17px; }
.conn-ok{ color:var(--ok-fg); }
.conn-bad{ color:var(--bad-fg); }
.conn-wait{ color:var(--warn-fg); }

/* plugins / tabs */
.plugin-actions{ display:flex; gap:5px; }
.plugin-list{ list-style:none; padding:0; margin:9px 0; }
.plugin-list li{ display:flex; align-items:center; gap:9px; padding:8px 10px;
  background:var(--surface2); margin-bottom:5px; border-radius:9px;
  font-family:var(--mono); font-size:12px; }
.plugin-list li .name{ flex:1; overflow:hidden; text-overflow:ellipsis; }
.tab-bar{ display:flex; gap:6px; margin-bottom:15px; border-bottom:1px solid var(--hairline);
  padding-bottom:10px; }
.tab-bar button{ background:transparent; border:1px solid var(--border); color:var(--dim);
  padding:6px 13px; border-radius:9px; font-size:12px; cursor:pointer; font-family:inherit; }
.tab-bar button:hover{ color:var(--text); }
.tab-bar button.active{ background:var(--text); color:var(--bg); border-color:var(--text);
  font-weight:700; }

/* strategy + journal */
.tiny{ font-size:11.5px; color:var(--dim2); }
.step{ display:flex; gap:10px; align-items:flex-start; background:var(--surface2);
  border:1px solid var(--border); border-radius:11px; padding:10px; margin-bottom:9px; }
.step.off{ opacity:.45; }
.step .num{ font-family:var(--mono); font-size:13px; color:var(--primary); min-width:20px;
  padding-top:10px; text-align:center; }
.step .body{ flex:1; min-width:0; }
.step .body input[type=text]{ margin-bottom:7px; }
.step .row2{ display:flex; gap:7px; align-items:center; flex-wrap:wrap; }
.step .row2 .check{ margin:0; font-size:11.5px; }
.mini{ background:transparent; border:1px solid var(--border2); color:var(--text);
  border-radius:8px; font-size:11.5px; padding:4px 9px; cursor:pointer; font-family:inherit; }
.mini:hover{ background:var(--border); }
.jrow{ display:flex; gap:9px; padding:7px 0; border-bottom:1px solid var(--hairline);
  font-size:12.5px; align-items:baseline; }
.jrow .jt{ color:var(--dim2); font-family:var(--mono); font-size:10.5px; white-space:nowrap; }
.jrow .je{ font-family:var(--mono); font-size:10.5px; padding:1px 7px; border-radius:6px;
  background:var(--surface3); color:var(--info); white-space:nowrap; }
.chip{ background:transparent; border:1px solid var(--border2); color:var(--dim);
  padding:5px 13px; border-radius:15px; font-size:11.5px; cursor:pointer; font-family:inherit; }
.chip.active{ background:var(--text); color:var(--bg); border-color:var(--text); font-weight:700; }
.chips{ display:flex; gap:7px; flex-wrap:wrap; }

/* trading desk */
.dk-grid{ display:grid; grid-template-columns:repeat(auto-fit,minmax(168px,1fr));
  gap:9px; margin:9px 0; }
.dk-cell{ display:flex; flex-direction:column; gap:3px; }
.dk-cell label{ font-size:11.5px; color:var(--dim2); margin:0; }
.dk-run{ background:var(--surface2); border:1px solid var(--border); border-radius:11px;
  padding:10px; font-size:12.5px; line-height:1.6; }

/* toast */
#toast{ position:fixed; bottom:96px; left:50%; transform:translateX(-50%) translateY(8px);
  background:var(--surface3); color:var(--text); padding:11px 22px; border-radius:22px;
  font-size:12.5px; opacity:0; transition:opacity .25s,transform .25s;
  z-index:2000; pointer-events:none; border:1px solid var(--border2);
  box-shadow:0 8px 28px var(--scrim-soft); max-width:80vw; }
#toast.show{ opacity:1; transform:translateX(-50%) translateY(0); }

/* ══════════════════ TRADERS BOT (new) ══════════════════ */
.tb-modes{ display:grid; grid-template-columns:repeat(auto-fit,minmax(212px,1fr)); gap:10px;
  margin:4px 0 14px; }
.tb-mode{ position:relative; text-align:left; background:var(--surface2);
  border:1px solid var(--border); border-radius:14px; padding:13px 14px; cursor:pointer;
  font-family:inherit; color:var(--text); transition:border-color .15s,background .15s,
  transform .12s; }
.tb-mode:hover{ border-color:var(--border2); transform:translateY(-1px); }
.tb-mode.on{ border-color:var(--primary); background:var(--tint-bg); }
.tb-mode .n{ font-size:10px; letter-spacing:.12em; text-transform:uppercase;
  color:var(--dim2); font-weight:800; }
.tb-mode .t{ font-size:14px; font-weight:700; margin:4px 0 6px; line-height:1.25; }
.tb-mode .d{ font-size:11.5px; color:var(--dim); line-height:1.5; }
.tb-mode .tick{ position:absolute; top:11px; right:13px; color:var(--primary);
  font-weight:800; font-size:15px; }

.tb-bar{ display:flex; gap:7px; flex-wrap:wrap; align-items:center; margin:10px 0 12px; }
.tb-pill{ font-size:11px; padding:4px 10px; border-radius:20px; background:var(--surface3);
  color:var(--dim); border:1px solid var(--border); white-space:nowrap; }
.tb-pill.ok{ background:var(--ok-bg); color:var(--ok-fg); border-color:var(--ok-line); }
.tb-pill.bad{ background:var(--bad-bg); color:var(--bad-fg); border-color:var(--bad-line); }
.tb-pill.warn{ background:var(--warn-bg); color:var(--warn-fg); }
.tb-pill b{ font-weight:800; }

.sig-card{ background:var(--surface2); border:1px solid var(--border); border-radius:14px;
  padding:12px 14px; margin-bottom:10px; }
.sig-card.buy{ border-left:4px solid var(--success); }
.sig-card.sell{ border-left:4px solid var(--danger); }
.sig-card.entered{ box-shadow:inset 0 0 0 1px var(--ok-line); }
.sig-head{ display:flex; gap:9px; align-items:center; flex-wrap:wrap; margin-bottom:4px; }
.sig-sym{ font-weight:800; font-size:15px; letter-spacing:.02em; }
.sig-side{ font-weight:800; font-size:11.5px; padding:2px 9px; border-radius:7px; }
.sig-side.buy{ background:var(--ok-bg); color:var(--ok-fg); }
.sig-side.sell{ background:var(--bad-bg); color:var(--bad-fg); }
.sig-tag{ font-size:10.5px; color:var(--dim2); font-family:var(--mono); }
.sig-grid{ display:grid; grid-template-columns:repeat(auto-fit,minmax(102px,1fr));
  gap:8px; margin:8px 0; }
.sig-kv{ background:var(--surface3); border-radius:9px; padding:7px 9px; min-width:0; }
.sig-kv b{ display:block; font-size:9.5px; letter-spacing:.09em; text-transform:uppercase;
  color:var(--dim2); font-weight:800; margin-bottom:2px; }
.sig-kv span{ font-size:12.5px; font-family:var(--mono); }
.sig-steps{ margin:8px 0 4px; }
.sig-step{ display:flex; gap:8px; font-size:12px; padding:2.5px 0; align-items:baseline; }
.sig-step .m{ width:14px; flex:0 0 14px; text-align:center; font-weight:800; }
.sig-step.ok .m{ color:var(--ok-fg); }
.sig-step.no .m{ color:var(--bad-fg); }
.sig-step.ok{ color:var(--text2); }
.sig-step.no{ color:var(--dim2); }
.sig-step .d{ color:var(--dim2); font-size:11px; }
.sig-actions{ display:flex; gap:6px; flex-wrap:wrap; margin-top:10px; }

.tb-chart{ width:100%; border-radius:12px; border:1px solid var(--border); display:block;
  background:var(--surface-deep); }
.tb-code{ font-family:var(--mono); background:var(--surface-deep); color:var(--text2);
  border:1px solid var(--border); border-radius:12px; margin:0; }
.tb-chatlog{ max-height:226px; overflow-y:auto; background:var(--surface-deep);
  border:1px solid var(--border); border-radius:12px; padding:10px; margin-bottom:8px;
  font-size:12.5px; line-height:1.55; }
.tb-chatlog .u{ color:var(--tint-fg); margin-bottom:7px; }
.tb-chatlog .a{ color:var(--text); margin-bottom:7px; }
.tb-chatlog .a b, .tb-chatlog .u b{ font-weight:800; }
.tb-chatlog .e{ color:var(--bad-fg); }
.tb-progress{ height:6px; border-radius:6px; background:var(--surface3); overflow:hidden;
  margin:6px 0 2px; }
.tb-progress i{ display:block; height:100%; background:var(--primary); }
/* the pair picker */
.sym-list{ max-height:290px; overflow-y:auto; background:var(--surface-deep);
  border:1px solid var(--border); border-radius:12px; padding:6px; margin:8px 0 12px; }
.sym-row{ display:flex; align-items:center; gap:9px; padding:5px 8px; border-radius:8px;
  font-size:12.5px; cursor:pointer; color:var(--text); margin:0; }
.sym-row:hover{ background:var(--hover); }
.sym-row input[type=checkbox]{ margin:0; }

/* hard stop / disconnect / theme */
#hs-btn{ background:var(--bad-bg); color:var(--bad-fg); border:1px solid var(--bad-line);
  border-radius:10px; padding:6px 12px; font-size:12.5px; font-weight:800; cursor:pointer;
  font-family:inherit; white-space:nowrap; transition:transform .1s,filter .14s; }
#hs-btn:hover{ filter:brightness(1.12); }
#hs-btn:active{ transform:scale(.97); }
#hs-btn.armed{ background:var(--danger); color:#fff; border-color:var(--danger); }
#theme-btn,#disc-btn{ background:transparent; border:1px solid var(--border);
  color:var(--text); border-radius:10px; padding:6px 11px; font-size:12.5px;
  cursor:pointer; font-family:inherit; white-space:nowrap; }
#theme-btn:hover,#disc-btn:hover{ background:var(--hover); }
#disc-btn{ color:var(--bad-fg); border-color:var(--bad-line); }
#disc-btn:hover{ background:var(--bad-bg); }

/* profiles + diagnosis */
.pf-row{ display:flex; align-items:center; gap:10px; background:var(--surface2);
  border:1px solid var(--border); border-radius:12px; padding:10px 12px; margin-bottom:8px; }
.pf-row.on{ border-color:var(--primary); background:var(--tint-bg); }
.pf-av{ width:30px; height:30px; border-radius:50%; display:grid; place-items:center;
  font-weight:800; font-size:13px; color:#fff; flex:0 0 30px;
  background:linear-gradient(135deg,var(--primary),var(--accent)); }
.pf-name{ font-weight:700; font-size:13.5px; }
.pf-meta{ font-size:11px; color:var(--dim2); }
.dg-area{ font-size:10px; letter-spacing:.1em; text-transform:uppercase; color:var(--dim2);
  font-weight:800; margin:14px 0 6px; }
.dg-row{ display:flex; gap:9px; align-items:flex-start; padding:7px 0;
  border-bottom:1px solid var(--hairline); font-size:12.5px; }
.dg-row .st{ flex:0 0 16px; text-align:center; font-weight:800; }
.dg-row.ok .st{ color:var(--ok-fg); }
.dg-row.no .st{ color:var(--bad-fg); }
.dg-row .nm{ font-weight:600; }
.dg-row .dt{ color:var(--dim2); font-size:11.5px; }
.dg-score{ display:flex; align-items:center; gap:12px; margin:6px 0 12px; }
.dg-score .big{ font-size:30px; font-weight:800; }

/* ══════════════════ RESPONSIVE ══════════════════ */
@media (max-width:1100px){
  .dk-grid{ grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); }
  .tb-modes{ grid-template-columns:1fr 1fr; }
}
@media (max-width:860px){
  #sidebar{ position:fixed; top:0; left:0; bottom:0; z-index:300; margin-left:0;
    transform:translateX(-100%); transition:transform .22s ease;
    box-shadow:14px 0 40px var(--scrim); }
  body.side-open #sidebar{ transform:translateX(0); }
  body.side-closed #sidebar{ margin-left:0; }
  #menu-btn{ display:grid; place-items:center; }
  #header-new{ display:block; }
  #side-close{ display:grid; place-items:center; margin-left:auto; background:transparent;
    border:none; color:var(--dim); font-size:15px; width:30px; height:30px;
    border-radius:8px; cursor:pointer; }
  #chat{ padding:20px 14px 8px; }
  #input-area{ padding:6px 12px 12px; }
  #continue-bar{ padding:0 12px 8px; }
  .msg.user{ max-width:88%; }
  #brand small{ display:none; }
  .modal{ padding:18px; border-radius:16px; }
  .modal-bg{ padding:0; align-items:flex-end; }
  .modal{ max-width:100%; width:100%; max-height:94vh; border-radius:18px 18px 0 0;
    border-bottom:none; }
  #header{ padding:8px 10px; gap:7px; flex-wrap:wrap; }
  .tb-modes{ grid-template-columns:1fr; }
  .sig-grid{ grid-template-columns:repeat(auto-fit,minmax(92px,1fr)); }
  #device-bar{ font-size:10.5px; }
}
@media (max-width:520px){
  #input-area{ padding:4px 9px 10px; }
  #composer{ border-radius:20px; padding:8px 10px 6px; }
  .msg{ font-size:14px; }
  #hs-btn,#theme-btn,#disc-btn{ padding:6px 9px; font-size:11.5px; }
  .sig-actions .btn-primary,.sig-actions .btn-secondary{ flex:1 1 auto; text-align:center; }
  .modal h3{ font-size:16px; }
  .tb-modes{ gap:8px; }
}
@media (max-height:600px){
  .modal{ max-height:96vh; }
}
@media (prefers-reduced-motion:reduce){
  *{ animation-duration:.01ms !important; transition-duration:.01ms !important; }
}
/* a very wide screen gets a comfortable reading column */
@media (min-width:1600px){
  #chat,#input-area,#continue-bar{ padding-left:max(22px,calc(50% - 460px));
    padding-right:max(22px,calc(50% - 460px)); }
}
</style>
</head>
<body>
<div id="app">

  <!-- ═══════════ SIDEBAR (ChatGPT / Claude style) ═══════════ -->
  <aside id="sidebar">
    <div id="side-head">
      <div id="brand"><h1>JMAK</h1><small>MACOS AGENT</small></div>
      <button id="side-close" onclick="toggleSidebar()" title="Close sidebar">✕</button>
    </div>

    <button id="new-chat" onclick="newSession()"><span>✎</span> New chat</button>

    <div id="side-scroll">
      <div id="side-label">Chats</div>
      <div id="session-list"></div>
      <div id="session-bar">
        <select id="session-select" onchange="switchSession(this.value)"></select>
        <button onclick="renameSession()">Rename</button>
        <button onclick="deleteSession()">✕</button>
      </div>
    </div>

    <div id="side-foot">
      <div id="actions">
        <button onclick="openStrategy()" title="Trading section — your strategy, risk &amp; target rules, signal terminal and MT5 connection"><span class="ic">🎯</span> Trading section</button>
        <button onclick="openTradersBot()" title="Traders Bot — offline signal scanner, offline scanner + entry, or offline scanner + AI trade management"><span class="ic">🤖</span> Traders Bot</button>
        <button onclick="openProfiles()" title="User profiles — create, switch, back up and restore a user's full data"><span class="ic">👤</span> Profiles</button>
        <button onclick="openSelfCheck()" title="Self Diagnosis &amp; Repair — JMAK checks itself and fixes what it can"><span class="ic">🩺</span> Self Diagnosis</button>
        <button onclick="openJournal()" title="Journal"><span class="ic">📓</span> Journal</button>
        <button onclick="openSettings()" title="Settings"><span class="ic">⚙</span> Settings</button>
        <button onclick="openPlugins()" title="Plugins"><span class="ic">🧩</span> Plugins</button>
        <button onclick="openSchedules()" title="Schedules"><span class="ic">📅</span> Schedules</button>
        <button onclick="openLearnings()" title="Learned approaches"><span class="ic">🧠</span> Learned approaches</button>
        <button onclick="openTradersBot()" title="Show the signal dashboard"><span class="ic">📡</span> Signal dashboard</button>
      </div>
      <div id="device-bar" onclick="openConnect()" title="macOS setup — click to see what JMAK uses to drive this Mac">
        <div class="db-row1">
          <span id="mode-badge">…</span>
          <span id="strict-badge" title="Super Strict mode is ON — no chatter, only execute + verify">⚡ STRICT</span>
          <span id="strat-badge" onclick="openStrategy()" title="Active strategy — click to open the Trading section"></span>
        </div>
        <div class="db-row2">
          <span id="device-info">connecting…</span>
          <span id="token-meter" title="real-time token burner">🔥 0 tok</span>
          <span class="conn-cta" id="conn-cta">Connect</span>
          <span class="conn-cta" id="disc-cta" onclick="event.stopPropagation();disconnectApp()" title="Disconnect this port and close the app">⏻</span>
        </div>
      </div>
    </div>
  </aside>

  <!-- ═══════════ MAIN ═══════════ -->
  <main id="main">
    <div id="header">
      <button id="menu-btn" onclick="toggleSidebar()" title="Menu">☰</button>
      <div id="header-title"><span class="dot">J</span><span class="t">JMAK</span></div>
      <div id="header-spacer"></div>
      <button id="theme-btn" onclick="toggleTheme()" title="Switch between dark and light theme">☀ Light</button>
      <button id="hs-btn" onclick="hardStop()" title="HARD STOP — force-stop JMAK right now, whatever it is doing">🛑 Hard Stop</button>
      <button id="disc-btn" onclick="disconnectApp()" title="Disconnect this port and close the app">⏻ Disconnect</button>
      <button id="header-new" onclick="newSession()">＋ New chat</button>
    </div>

    <div id="chat"></div>

    <div id="continue-bar">
      <button id="continue-btn" onclick="continueRun()">▶ Continue from where you left off</button>
    </div>

    <div id="input-area">
      <div id="composer">
        <div id="attachment-chips"></div>
        <textarea id="input" placeholder="Ask JMAK to do something…" rows="1"></textarea>
        <div id="composer-row">
          <div id="input-top">
            <select id="agent-select"></select>
            <label id="long-term-label"><input type="checkbox" id="long-term-cb"> Long-term</label>
          </div>
          <div id="input-bottom">
            <button id="attach-btn" onclick="document.getElementById('file-input').click()" title="Attach file">📎</button>
            <input type="file" id="file-input" style="display:none" multiple onchange="handleFiles(this.files)">
            <button id="ptt-btn" oncontextmenu="return false" title="Hold to talk">🎙 Hold to talk</button>
            <button id="mic-btn" onclick="toggleMic()" title="Voice input (speech to text)">🎤</button>
            <button id="speak-btn" onclick="toggleVoiceMode()" title="Voice mode: speak replies">🔊</button>
            <button id="stop" onclick="stopRun()">■</button>
            <button id="send" onclick="sendMessage()">↑</button>
          </div>
        </div>
      </div>
      <div id="footnote">JMAK can make mistakes. Check important info.</div>
    </div>
  </main>

</div>
<div id="modals"></div>
<div id="toast"></div>

<script>
let lastId = 0, isRunning = false, sessions = [], pendingAttachments = [], lastIncomplete = false;
let cachedProviders = {};
const chartInstances = {};

function $(id) { return document.getElementById(id); }
function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g,
  c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
async function api(path, opts) {
  try { const r = await fetch(path, opts); return await r.json(); }
  catch (e) { return {error: String(e)}; }
}
function toast(msg) {
  const t = $('toast'); t.textContent = msg; t.classList.add('show');
  setTimeout(() => t.classList.remove('show'), 2000);
}
function addMsg(role, text, extra) {
  const c = $('chat');
  const d = document.createElement('div');
  d.className = 'msg ' + role + (extra ? ' ' + extra : '');
  d.textContent = text;
  c.appendChild(d); c.scrollTop = c.scrollHeight;
  return d;
}
function clearChat() { $('chat').innerHTML = ''; }
let superStrict = false;
function applyStrictBadge(on) {
  superStrict = !!on;
  const sb = $('strict-badge');
  if (sb) sb.style.display = on ? 'inline-block' : 'none';
}
function renderTokens(s) {
  if (!s) return;
  const el = $('token-meter'); if (!el) return;
  const r = s.run || {}; const ses = s.session || {};
  el.textContent = '🔥 ' + (r.total_tokens || 0).toLocaleString() + ' tok · $' +
    Number(r.cost_usd || 0).toFixed(4) + ' · ⚡' +
    Number(s.burn_rate_per_min || 0).toLocaleString() + '/min';
  el.title = 'This run: ' + (r.prompt_tokens || 0) + ' in / ' + (r.completion_tokens || 0) +
    ' out · ' + (r.calls || 0) + ' calls' + (r.estimated ? ' (estimated)' : '') +
    '\nSession total: ' + (ses.total_tokens || 0).toLocaleString() + ' tok · $' +
    Number(ses.cost_usd || 0).toFixed(4) +
    '\nElapsed: ' + (s.elapsed_s || 0) + 's · ' + (s.provider || '') + '/' + (s.model || '');
}
async function refreshTokens() {
  try { renderTokens(await api('/api/tokens')); } catch (e) {}
}

function addVisual(viz) {
  const c = $('chat');
  const div = document.createElement('div');
  div.className = 'msg visual';
  const title = viz.title ? `<h4>${esc(viz.title)}</h4>` : '';
  div.innerHTML = title;
  if (viz.type === 'chart') {
    const canvas = document.createElement('canvas');
    canvas.id = 'chart-' + viz.id;
    div.appendChild(canvas);
    c.appendChild(div); c.scrollTop = c.scrollHeight;
    if (typeof Chart !== 'undefined') {
      try {
        const cfg = { type: viz.chart_type || 'bar', data: viz.data || {},
          options: Object.assign({responsive: true, maintainAspectRatio: true}, viz.options || {})};
        chartInstances[viz.id] = new Chart(canvas, cfg);
      } catch (e) {
        div.innerHTML += `<p style="color:var(--danger)">Chart error: ${esc(e.message)}</p>`;
      }
    } else {
      div.innerHTML += '<p style="color:var(--dim)">Chart.js not loaded</p>';
    }
  } else if (viz.type === 'diagram') {
    const mdiv = document.createElement('div');
    mdiv.className = 'mermaid';
    mdiv.textContent = viz.content || '';
    div.appendChild(mdiv);
    c.appendChild(div); c.scrollTop = c.scrollHeight;
    if (typeof mermaid !== 'undefined') {
      try { mermaid.run({nodes: [mdiv]}); } catch (e) {}
    }
  } else if (viz.type === 'html') {
    const iframe = document.createElement('iframe');
    iframe.sandbox = 'allow-scripts';
    iframe.srcdoc = viz.content || '';
    iframe.style.cssText = 'width:100%;height:420px;border:1px solid #475569;border-radius:6px;background:#1e293b';
    div.appendChild(iframe);
    c.appendChild(div); c.scrollTop = c.scrollHeight;
  }
}

async function handleFiles(files) {
  for (const f of files) {
    const reader = new FileReader();
    reader.onload = async () => {
      const b64 = reader.result.split(',')[1];
      const res = await api('/api/upload', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({name: f.name, type: f.type, data: b64}),
      });
      if (res.id) {
        pendingAttachments.push(res);
        renderAttachments();
        await api('/api/session/attach', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({id: res.id}),
        });
      } else { toast('Upload failed: ' + (res.error || 'unknown')); }
    };
    reader.readAsDataURL(f);
  }
}

function renderAttachments() {
  const c = $('attachment-chips');
  c.innerHTML = '';
  pendingAttachments.forEach((att, i) => {
    const chip = document.createElement('div');
    chip.className = 'att-chip';
    chip.innerHTML = `<span>📎 ${esc(att.name)}</span><button onclick="removeAttachment(${i})">×</button>`;
    c.appendChild(chip);
  });
}
function removeAttachment(idx) { pendingAttachments.splice(idx, 1); renderAttachments(); }

async function poll() {
  try {
    const r = await api(`/api/poll?since=${lastId}&timeout=25`);
    try {
      if (r.events) for (const ev of r.events) handleEvent(ev);
    } finally {
      if (r.next_id) lastId = r.next_id;
    }
  } catch (e) {}
  setTimeout(poll, 100);
}

function handleEvent(ev) {
  if (ev.type === 'agent_event') {
    const k = ev.kind, p = ev.payload;
    if (k === 'phase') addMsg('phase', p);
    else if (k === 'step') {
      const [i, total, desc, state] = p;
      const mark = {running:'▸', ok:'✓', fail:'✕'}[state] || '·';
      addMsg('tool', `[${i}/${total}] ${mark} ${desc}`,
              state === 'ok' ? 'ok' : (state === 'fail' ? 'fail' : ''));
    } else if (k === 'stream') { if (!superStrict) addMsg('agent', String(p)); }
    else if (k === 'tokens') renderTokens(p);
  } else if (ev.type === 'confirm_request') showConfirm(ev);
  else if (ev.type === 'run_start') {
    isRunning = true; $('send').disabled = true; $('stop').style.display = 'block';
    $('continue-bar').classList.remove('show');
  } else if (ev.type === 'run_end') {
    isRunning = false; $('send').disabled = false; $('stop').style.display = 'none';
    lastIncomplete = !!ev.incomplete;
    if (ev.tokens) renderTokens(ev.tokens);
    if (lastIncomplete) $('continue-bar').classList.add('show');
    refreshSessions();
  } else if (ev.type === 'schedule_fired') {
    addMsg('phase', `📅 Schedule fired: ${ev.agent}`);
  } else if (ev.type === 'visual') {
    addVisual(ev.data);
  } else if (ev.type === 'subagent_start') {
    const d = addMsg('subagent', '');
    d.innerHTML = `<div class="role">🔹 Subagent [${esc(ev.role)}]</div><div>${esc(ev.task)}</div>`;
  } else if (ev.type === 'subagent_end') {
  } else if (ev.type === 'subagent_output') {
    const d = addMsg('subagent', '');
    d.innerHTML = `<div class="role">✔ Subagent [${esc(ev.role)}] done</div><div style="font-size:11px;margin-top:4px;color:var(--dim)">${esc(ev.output)}</div>`;
  } else if (ev.type === 'final_output') {
    const chat = $('chat');
    const lastMsg = chat.lastElementChild;
    const lastIsAgent = lastMsg && lastMsg.classList.contains('agent');
    const lastText = lastIsAgent ? (lastMsg.textContent || '').trim() : '';
    const finalText = (ev.text || '').trim();
    if (finalText && finalText !== lastText) {
      addMsg('agent', ev.text);
    }
    // Voice mode only: speak the reply, summarising long answers first.
    if (finalText && voiceMode && voiceSettings.auto_speak) speakReply(finalText);
  }
}

function showConfirm(ev) {
  const modal = document.createElement('div'); modal.className = 'modal-bg';
  let body = `<h3>${esc(ev.title)}</h3><p>${esc(ev.message)}</p>`;
  let btns = '';
  if (ev.kind === 'yesno') {
    btns = `<button class="btn-danger" onclick="answer('${ev.req_id}', false)">Cancel</button>
            <button class="btn-primary" onclick="answer('${ev.req_id}', true)">Confirm</button>`;
  } else if (ev.kind === 'input') {
    body += `<input type="text" id="ci-${ev.req_id}" value="${esc(ev.default || '')}" placeholder="Your answer…">`;
    btns = `<button class="btn-secondary" onclick="answer('${ev.req_id}', '')">Skip</button>
            <button class="btn-primary" onclick="answerInput('${ev.req_id}')">Send</button>`;
  } else if (ev.kind === 'choice') {
    btns = ev.options.map((o, i) =>
      `<button class="${i === 0 ? 'btn-primary' : 'btn-secondary'}" onclick='answer(${JSON.stringify(ev.req_id)}, ${JSON.stringify(o)})'>${esc(o)}</button>`
    ).join('');
  }
  modal.setAttribute('data-confirm-req', ev.req_id);
  modal.setAttribute('data-confirm-kind', ev.kind || 'yesno');
  modal.innerHTML = `<div class="modal">${body}<div class="modal-buttons">${btns}</div></div>`;
  $('modals').appendChild(modal);
  syncBodyLock();
  const inp = modal.querySelector('input[type=text]');
  if (inp) setTimeout(() => inp.focus(), 100);
}
async function answer(reqId, value) {
  await api('/api/confirm', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({req_id: reqId, value})});
  $('modals').innerHTML = '';
}
function answerInput(reqId) { const val = $('ci-' + reqId).value; answer(reqId, val); }

async function sendMessage() {
  if (isRunning) return;
  const input = $('input').value.trim();
  const agent = $('agent-select').value;
  if (!input) return;
  addMsg('user', input);
  $('input').value = ''; $('input').style.height = 'auto';
  await api('/api/run', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({agent, input, long_term: $('long-term-cb').checked})});
  pendingAttachments = []; renderAttachments();
}

async function stopRun() { await api('/api/cancel', {method: 'POST'}); }
async function continueRun() {
  if (isRunning) return;
  await api('/api/continue', {method: 'POST'});
  $('continue-bar').classList.remove('show');
}

let lastMode = null;
async function refreshStatus() {
  const d = await api('/api/status');
  if (d.error) return;
  const badge = $('mode-badge');
  badge.textContent = d.mode; badge.className = d.mode;
  $('device-info').textContent = `${d.device || 'Mac'} · ${d.platform || 'macOS'} ${d.os || d.windows || '?'}`;
  $('device-info').style.color = '';
  const cta = $('conn-cta');
  if (cta) cta.textContent = (d.acc === 'granted') ? 'Ready ✓' : 'Setup →';
  lastMode = d.mode;
  // the theme follows the profile (kept in settings.json) unless the browser
  // already has a local preference
  let local = '';
  try { local = localStorage.getItem('jmak-theme') || ''; } catch (e) {}
  if (!local && d.theme) applyTheme(d.theme, false);
}
async function refreshAgents() {
  const d = await api('/api/agents');
  const sel = $('agent-select'); sel.innerHTML = '';
  for (const a of d.agents || []) {
    const o = document.createElement('option'); o.value = a.name; o.textContent = a.name;
    sel.appendChild(o);
  }
}
async function refreshSessions() {
  const d = await api('/api/sessions');
  sessions = d.sessions || [];
  const sel = $('session-select'); sel.innerHTML = '';
  for (const s of sessions) {
    const o = document.createElement('option'); o.value = s.id;
    o.textContent = s.title + (s.current ? ' ●' : '') + ` (${s.count})`;
    if (s.current) o.selected = true;
    sel.appendChild(o);
  }
  try { paintSessionList(); } catch (e) {}
}
async function loadMessages() {
  const d = await api('/api/session/messages');
  clearChat();
  for (const m of d.messages || []) addMsg(m.role === 'user' ? 'user' : 'agent', m.content);
  if (d.last_run_incomplete) $('continue-bar').classList.add('show');
}
async function switchSession(id) {
  await api('/api/sessions/switch', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id})});
  await loadMessages(); await refreshSessions();
}
async function newSession() {
  const title = prompt('Session title (blank = auto):', '');
  if (title === null) return;
  await api('/api/sessions/new', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({title})});
  await loadMessages(); await refreshSessions();
}
async function renameSession() {
  const id = $('session-select').value;
  const s = sessions.find(x => x.id === id);
  const title = prompt('New title:', s?.title || '');
  if (title === null) return;
  await api('/api/sessions/rename', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id, title})});
  await refreshSessions();
}
async function deleteSession() {
  const id = $('session-select').value;
  if (!confirm('Delete this session?')) return;
  await api('/api/sessions/delete', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id})});
  await loadMessages(); await refreshSessions();
}

function updateModelOptions() {
  const sel = $('s-provider');
  if (!sel) return;
  const p = sel.value;
  const info = cachedProviders[p] || {};
  const models = info.models || [];
  const def = info.default_model || (models[0] || '');
  const dl = $('s-model-list');
  const inp = $('s-model');
  if (!dl || !inp) return;
  dl.innerHTML = '';
  for (const m of models) {
    const o = document.createElement('option');
    o.value = m;
    dl.appendChild(o);
  }
  // If the current model isn't a preset for the new provider, reset to its default.
  if (def && models.indexOf(inp.value) === -1) {
    inp.value = def;
  }
}

async function openSettings() {
  const d = await api('/api/settings');
  const s = d.settings || {}; const keys = s.keys || {};
  if (!voiceLangs.length) await loadVoiceSettings();
  const vs = Object.assign({}, voiceSettings, s.voice || {});
  pttKeyDraft = vs.ptt_key || '';
  function langOpts(sel) {
    return (voiceLangs || []).map(l =>
      `<option value="${esc(l.code)}" ${l.code === sel ? 'selected' : ''}>${esc(l.label)}</option>`).join('');
  }
  const providers = d.providers || {};
  cachedProviders = providers;
  const dp = d.effective_provider || s.default_provider || 'openai';
  const dm = d.effective_model || s.default_model || '';

  let providerOpts = '';
  for (const [k, v] of Object.entries(providers)) {
    providerOpts += `<option value="${k}" ${k === dp ? 'selected' : ''}>${esc(v.label || k)}</option>`;
  }
  const pInfo = providers[dp] || {};
  const models = pInfo.models || [];
  const selModel = dm || pInfo.default_model || (models[0] || '');
  let modelOpts = '';
  for (const m of models) {
    modelOpts += `<option value="${esc(m)}"></option>`;
  }

  let html = `<div class="modal">
    <h3>Settings</h3>
    <h4>🎯 Default Model</h4>
    <label>Default provider</label>
    <select id="s-provider" onchange="updateModelOptions()">${providerOpts}</select>
    <label>Default model <span style="color:var(--dim);font-size:10px;font-weight:400">(type any model name)</span></label>
    <input type="text" id="s-model" list="s-model-list" value="${esc(selModel)}" placeholder="e.g. gpt-4o-mini, claude-sonnet-4-5, or your custom model">
    <datalist id="s-model-list">${modelOpts}</datalist>
    <p style="font-size:11px;color:var(--dim)">Used by all built-in agents (Auto-Pilot, Vision, Communications). The list is only a suggestion — type any model name your provider supports. If the stored provider has no key, JMAK automatically uses the first provider that does.</p>
    <h4>🧠 AI Brain Improvements</h4>
    <label class="check"><input type="checkbox" id="s-brain" ${s.brain_improvements ? 'checked' : ''}>
      Save and reuse successful automation sequences</label>
    <label class="check"><input type="checkbox" id="s-adaptive" ${s.adaptive_thinking ? 'checked' : ''}>
      Adaptive thinking (auto-adjust effort)</label>
    <label>Thinking effort</label>
    <select id="s-effort">
      <option value="auto" ${s.thinking_effort==='auto'?'selected':''}>Auto (adaptive)</option>
      <option value="low" ${s.thinking_effort==='low'?'selected':''}>Low — fast, cheap</option>
      <option value="medium" ${s.thinking_effort==='medium'?'selected':''}>Medium — balanced</option>
      <option value="high" ${s.thinking_effort==='high'?'selected':''}>High — thorough</option>
    </select>
    <label>When tools are attached (reasoning_effort guard)</label>
    <select id="s-reason-mode">
      <option value="omit" ${(s.reasoning_tool_mode||'omit')==='omit'?'selected':''}>Omit reasoning_effort — fix HTTP 400 (recommended)</option>
      <option value="none" ${s.reasoning_tool_mode==='none'?'selected':''}>Send reasoning_effort = "none"</option>
      <option value="responses" ${s.reasoning_tool_mode==='responses'?'selected':''}>Use /v1/responses endpoint (keeps full reasoning)</option>
      <option value="keep" ${s.reasoning_tool_mode==='keep'?'selected':''}>Keep — send as before (may 400 on some models)</option>
    </select>
    <p style="font-size:11px;color:var(--dim)">Providers like gpt-6.2-sol / gpt-6-luna refuse
    "Function tools with reasoning_effort" on /v1/chat/completions. "Omit" drops
    reasoning_effort only on rounds that carry tools; rounds without tools still get it.</p>
    <label>Max tools sent per request <span style="color:var(--dim);font-size:10px;font-weight:400">(blank = default 128)</span></label>
    <input type="number" id="s-max-tools" value="${esc(String(s.max_tools ?? ''))}" min="1" max="1000" placeholder="128">
    <label>Max subagents (parallel helpers)</label>
    <input type="number" id="s-max-subs" value="${s.max_subagents || 5}" min="1" max="20">
    <h4>⚡ Super Strict mode</h4>
    <label class="check"><input type="checkbox" id="s-super-strict" ${s.super_strict ? 'checked' : ''}>
      Super Strict — zero chatter: plan → execute → verify → done</label>
    <label class="check"><input type="checkbox" id="s-plan-mode" ${s.plan_mode !== false ? 'checked' : ''}>
      Task planning — split tasks into verified steps</label>
    <label class="check"><input type="checkbox" id="s-token-meter" ${s.token_meter !== false ? 'checked' : ''}>
      Real-time token burner meter</label>
    <h4>Safety</h4>
    <label class="check"><input type="checkbox" id="s-auto-confirm" ${s.auto_confirm ? 'checked' : ''}>
      Auto-confirm all actions <span style="color:var(--warning)">⚠</span></label>
    <label class="check"><input type="checkbox" id="s-dry-run" ${s.dry_run ? 'checked' : ''}>
      Dry run (plan only)</label>
    <label class="check"><input type="checkbox" id="s-supervisor" ${s.supervisor ? 'checked' : ''}>
      Supervisor verification</label>
    <h4>Round limits</h4>
    <label>Max rounds (normal runs)</label>
    <input type="number" id="s-max-rounds" value="${esc(String(s.max_rounds ?? 40))}" min="1" max="200">
    <label>Max rounds (long-term mode)</label>
    <input type="number" id="s-long-max-rounds" value="${esc(String(s.long_term_max_rounds ?? 200))}" min="1" max="500">
    <h4>🎙 Voice (speech to text &amp; text to speech)</h4>
    <label class="check"><input type="checkbox" id="s-voice-enabled" ${vs.voice_enabled ? 'checked' : ''}>
      Show voice controls (mic + speaker)</label>
    <label class="check"><input type="checkbox" id="s-auto-speak" ${vs.auto_speak ? 'checked' : ''}>
      In voice mode, automatically speak each reply</label>
    <label class="check"><input type="checkbox" id="s-voice-autosend" ${vs.voice_auto_send ? 'checked' : ''}>
      Send the voice-to-text message automatically after recording</label>
    <label>Speech input language (microphone)</label>
    <select id="s-stt-lang">${langOpts(vs.stt_lang)}</select>
    <label>Text-to-speech language (voice)</label>
    <select id="s-tts-lang">${langOpts(vs.tts_lang)}</select>
    <label>Speaking rate <span id="s-rate-val" style="color:var(--dim)">${esc(String(vs.tts_rate))}</span></label>
    <input type="range" id="s-tts-rate" min="0.5" max="2" step="0.05" value="${esc(String(vs.tts_rate))}"
           oninput="$('s-rate-val').textContent=this.value">
    <label>Voice pitch <span id="s-pitch-val" style="color:var(--dim)">${esc(String(vs.tts_pitch))}</span></label>
    <input type="range" id="s-tts-pitch" min="0" max="2" step="0.05" value="${esc(String(vs.tts_pitch))}"
           oninput="$('s-pitch-val').textContent=this.value">
    <label>Summarise replies for speech when longer than (characters)</label>
    <input type="number" id="s-summary-threshold" value="${esc(String(vs.summary_threshold ?? 280))}" min="60" max="5000">
    <div style="font-size:10px;color:var(--dim);margin:-4px 0 6px">Voice only — on-screen answers are never shortened.</div>
    <div style="font-size:10px;color:var(--dim);margin-bottom:6px">${(SR ? '' : '⚠ Speech recognition unavailable in this browser. ') + (SS ? '' : '⚠ Speech synthesis unavailable.')}</div>
    <h4>🎙 Hold-to-talk (push to talk)</h4>
    <label class="check"><input type="checkbox" id="s-ptt-enabled" ${vs.ptt_enabled !== false ? 'checked' : ''}>
      Hold-to-talk button in the message bar (press &amp; hold to speak)</label>
    <label class="check"><input type="checkbox" id="s-ptt-autosend" ${vs.ptt_auto_send !== false ? 'checked' : ''}>
      Send the message automatically when I release the button</label>
    <label>Push-to-talk key <span style="color:var(--dim);font-weight:400">(works while you are in any other app)</span></label>
    <div class="conn-row">
      <input type="text" id="s-ptt-key" readonly value="${esc(pttPrettySpec(vs.ptt_key))}" placeholder="not set">
      <button type="button" class="btn-secondary" onclick="pttStartCapture()">🎯 Set key</button>
      <button type="button" class="btn-secondary" onclick="pttClearKey()">✕ Clear</button>
    </div>
    <div id="s-ptt-status" style="font-size:11px;color:var(--dim);margin:-4px 0 8px">${esc(pttHotkeyNote())}</div>
    <h4>API Keys</h4>`;
  const _ovs = (s.provider_overrides || {});
  const _cps = (s.custom_providers || {});
  for (const p of [...Object.keys(providers), ...Object.keys(_cps)]) {
    html += `<label>${esc(p)}</label>
             <input type="password" id="key-${esc(p)}" value="${esc(keys[p] || '')}" placeholder="sk-...">`;
  }
  html += `<h4>🔌 Manual endpoint configuration</h4>
    <p style="font-size:11px;color:var(--dim)">Override the API endpoint (base URL), adapter,
    default model or model list for any provider — or add your own provider. Leave a field
    blank to keep the built-in value. Changes apply immediately and survive restarts.</p>
    <div id="s-endpoints">`;
  for (const [pk, pv] of Object.entries(providers)) {
    const o = _ovs[pk] || {};
    html += `<div class="ep-row" data-provider="${esc(pk)}" style="border:1px solid var(--border);border-radius:8px;padding:8px;margin-bottom:8px">
      <strong style="font-size:12px">${esc(pv.label || pk)} <span style="color:var(--dim);font-weight:400">(${esc(pk)})</span></strong>
      <label style="font-size:11px">Base URL / endpoint <span style="color:var(--dim)">(blank = ${esc(pv.base_url || 'built-in')})</span></label>
      <input type="text" class="ep-url" data-p="${esc(pk)}" value="${esc(o.base_url || '')}" placeholder="${esc(pv.base_url || 'built-in default')}">
      <label style="font-size:11px">Adapter</label>
      <select class="ep-adapter" data-p="${esc(pk)}">
        <option value="" ${!o.adapter?'selected':''}>built-in (${esc(pv.adapter || 'openai')})</option>
        <option value="openai" ${o.adapter==='openai'?'selected':''}>openai (chat/completions)</option>
        <option value="anthropic" ${o.adapter==='anthropic'?'selected':''}>anthropic</option>
        <option value="gemini" ${o.adapter==='gemini'?'selected':''}>gemini</option>
      </select>
      <label style="font-size:11px">Default model override</label>
      <input type="text" class="ep-model" data-p="${esc(pk)}" value="${esc(o.default_model || '')}" placeholder="${esc(pv.default_model || '')}">
      <label style="font-size:11px">Model list override (comma separated)</label>
      <input type="text" class="ep-models" data-p="${esc(pk)}" value="${esc((o.models || []).join(', '))}" placeholder="${esc((pv.models || []).join(', '))}">
    </div>`;
  }
  for (const [pk, c] of Object.entries(_cps)) {
    html += `<div class="ep-row ep-custom" data-provider="${esc(pk)}" style="border:1px dashed var(--accent);border-radius:8px;padding:8px;margin-bottom:8px">
      <strong style="font-size:12px;color:var(--accent)">custom: ${esc(pk)}</strong>
      <label style="font-size:11px">Base URL / endpoint</label>
      <input type="text" class="ep-url" data-p="${esc(pk)}" value="${esc(c.base_url || '')}">
      <label style="font-size:11px">Adapter</label>
      <select class="ep-adapter" data-p="${esc(pk)}">
        <option value="openai" ${c.adapter!=='anthropic'&&c.adapter!=='gemini'?'selected':''}>openai</option>
        <option value="anthropic" ${c.adapter==='anthropic'?'selected':''}>anthropic</option>
        <option value="gemini" ${c.adapter==='gemini'?'selected':''}>gemini</option>
      </select>
      <label style="font-size:11px">Default model</label>
      <input type="text" class="ep-model" data-p="${esc(pk)}" value="${esc(c.default_model || '')}">
      <label style="font-size:11px">Model list (comma separated)</label>
      <input type="text" class="ep-models" data-p="${esc(pk)}" value="${esc((c.models || []).join(', '))}">
      <label style="font-size:11px">Delete this custom provider</label>
      <input type="checkbox" class="ep-delete" data-p="${esc(pk)}">
    </div>`;
  }
  html += `</div>
    <div style="border:1px dashed var(--border);border-radius:8px;padding:8px;margin-bottom:8px">
      <strong style="font-size:12px">➕ Add a custom provider</strong>
      <label style="font-size:11px">Provider id (no spaces)</label><input type="text" id="np-id" placeholder="mylab">
      <label style="font-size:11px">Label</label><input type="text" id="np-label" placeholder="My Lab">
      <label style="font-size:11px">Base URL / endpoint</label><input type="text" id="np-url" placeholder="https://api.example.com/v1/chat/completions">
      <label style="font-size:11px">Adapter</label>
      <select id="np-adapter"><option value="openai">openai</option><option value="anthropic">anthropic</option><option value="gemini">gemini</option></select>
      <label style="font-size:11px">Default model</label><input type="text" id="np-model" placeholder="my-model">
      <label style="font-size:11px">Model list (comma separated)</label><input type="text" id="np-models" placeholder="my-model, my-model-mini">
    </div>
    <div class="modal-buttons">
    <button class="btn-secondary" onclick="closeModal()">Cancel</button>
    <button class="btn-primary" onclick="saveSettings()">Save</button>
  </div></div>`;
  const m = document.createElement('div'); m.className = 'modal-bg'; m.innerHTML = html;
  $('modals').appendChild(m);
}

async function saveSettings() {
  const keys = {};
  document.querySelectorAll('#modals input[id^="key-"]').forEach(inp => {
    const p = inp.id.slice(4);
    const v = inp.value.trim();
    if (v && !v.startsWith('•')) keys[p] = v;
  });
  const strictOn = $('s-super-strict').checked;
  await api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({
      super_strict: strictOn,
      plan_mode: $('s-plan-mode').checked,
      token_meter: $('s-token-meter').checked,
      auto_confirm: $('s-auto-confirm').checked,
      dry_run: $('s-dry-run').checked,
      supervisor: $('s-supervisor').checked,
      brain_improvements: $('s-brain').checked,
      adaptive_thinking: $('s-adaptive').checked,
      thinking_effort: $('s-effort').value,
      reasoning_tool_mode: $('s-reason-mode') ? $('s-reason-mode').value : 'omit',
      max_tools: $('s-max-tools') && $('s-max-tools').value ? parseInt($('s-max-tools').value) : 0,
      provider_overrides: (() => {
        const out = {};
        document.querySelectorAll('#s-endpoints .ep-row:not(.ep-custom)').forEach(row => {
          const p = row.dataset.provider;
          const o = {};
          const url = row.querySelector('.ep-url').value.trim();
          const ad = row.querySelector('.ep-adapter').value;
          const dm = row.querySelector('.ep-model').value.trim();
          const ml = row.querySelector('.ep-models').value.trim();
          if (url) o.base_url = url;
          if (ad) o.adapter = ad;
          if (dm) o.default_model = dm;
          if (ml) o.models = ml;
          if (Object.keys(o).length) out[p] = o;
          else out[p] = {_clear: true};
        });
        return out;
      })(),
      custom_providers: (() => {
        const out = {};
        document.querySelectorAll('#s-endpoints .ep-custom').forEach(row => {
          const p = row.dataset.provider;
          const del = row.querySelector('.ep-delete');
          out[p] = {base_url: row.querySelector('.ep-url').value.trim(),
                    adapter: row.querySelector('.ep-adapter').value,
                    default_model: row.querySelector('.ep-model').value.trim(),
                    models: row.querySelector('.ep-models').value.trim(),
                    _delete: del ? del.checked : false};
        });
        const nid = ($('np-id') || {}).value;
        if (nid && nid.trim()) {
          out[nid.trim()] = {label: ($('np-label')||{}).value || nid.trim(),
                             base_url: ($('np-url')||{}).value.trim(),
                             adapter: ($('np-adapter')||{}).value || 'openai',
                             default_model: ($('np-model')||{}).value.trim(),
                             models: ($('np-models')||{}).value.trim()};
        }
        return out;
      })(),
      max_subagents: parseInt($('s-max-subs').value) || 5,
      max_rounds: parseInt($('s-max-rounds').value) || 40,
      long_term_max_rounds: parseInt($('s-long-max-rounds').value) || 200,
      default_provider: $('s-provider').value,
      default_model: $('s-model').value,
      keys,
      voice: {
        voice_enabled: $('s-voice-enabled').checked,
        auto_speak: $('s-auto-speak').checked,
        stt_lang: $('s-stt-lang').value,
        tts_lang: $('s-tts-lang').value,
        tts_rate: parseFloat($('s-tts-rate').value) || 1.0,
        tts_pitch: parseFloat($('s-tts-pitch').value) || 1.0,
        tts_voice: voiceSettings.tts_voice || '',
        summary_threshold: parseInt($('s-summary-threshold').value) || 280,
        ptt_enabled: !!($('s-ptt-enabled') || {}).checked,
        ptt_auto_send: !!($('s-ptt-autosend') || {}).checked,
        voice_auto_send: !!($('s-voice-autosend') || {}).checked,
        ptt_key: pttKeyDraft,
      },
    })});
  closeModal(); applyStrictBadge(strictOn); toast('Settings saved');
  try { await loadVoiceSettings(); await pttPoll(); } catch (e) {}
}

let currentPluginTab = 'plugins';
async function openPlugins() {
  const d = await api('/api/plugins');
  const plugins = d.plugins || [];
  const files = d.files || [];
  const mcpData = await api('/api/mcp');
  const mcpServers = mcpData.servers || [];
  const readme = await api('/api/plugins/readme');
  let tabs = `<div class="tab-bar">
    <button class="${currentPluginTab==='plugins'?'active':''}" onclick="switchPluginTab('plugins')">Plugins (${plugins.length})</button>
    <button class="${currentPluginTab==='mcp'?'active':''}" onclick="switchPluginTab('mcp')">MCP (${mcpServers.length})</button>
    <button class="${currentPluginTab==='readme'?'active':''}" onclick="switchPluginTab('readme')">📖 How to build</button>
  </div>`;
  let body = '';
  if (currentPluginTab === 'plugins') {
    body = `<p>Plugin folder: <code>${esc(d.dir)}</code></p>
            <div class="plugin-actions" style="margin-bottom:8px">
              <button class="btn-primary btn-sm" onclick="importPlugin()">📥 Import</button>
              <button class="btn-secondary btn-sm" onclick="reloadPlugins()">↻ Reload</button>
            </div>`;
    if (plugins.length) {
      body += `<ul class="plugin-list">`;
      for (const p of plugins) {
        body += `<li><span class="name">${esc(p)}</span>
          <button class="btn-secondary btn-sm" onclick="editPlugin('${esc(p)}')">✏ Edit</button>
          <button class="btn-danger btn-sm" onclick="deletePlugin('${esc(p)}')">🗑</button>
        </li>`;
      }
      body += `</ul>`;
    } else { body += `<p><em>No plugins loaded</em></p>`; }
    if (files.length) {
      body += `<p style="font-size:11px;margin-top:12px">Files on disk: ${files.map(f => `<code>${esc(f)}</code>`).join(', ')}</p>`;
    }
  } else if (currentPluginTab === 'mcp') {
    body = `<p>MCP (Model Context Protocol) servers run as local processes; their tools are
            exposed to the agent as <code>mcp_&lt;tool&gt;</code>.</p>
            <button class="btn-primary btn-sm" onclick="addMCPServer()">+ Add MCP Server</button>
            <table style="margin-top:12px">
              <thead><tr><th>Name</th><th>Command</th><th></th></tr></thead><tbody>`;
    const disMap = mcpData.disabled_tools || {};
    for (const s of mcpServers) {
      const nOff = (disMap[s.name] || []).length;
      body += `<tr><td>${esc(s.name)}</td><td><code>${esc(s.command)}</code></td>
        <td><button class="btn-secondary btn-sm" onclick="mcpTools('${esc(s.name)}')">🔧 Tools${nOff ? ' (' + nOff + ' off)' : ''}</button>
            <button class="btn-secondary btn-sm" onclick="editMCPServer('${esc(s.name)}','${esc(s.command)}')">✏ Edit</button>
            <button class="btn-danger btn-sm" onclick="delMCPServer('${esc(s.name)}')">🗑</button></td></tr>`;
    }
    if (!mcpServers.length) body += '<tr><td colspan="3"><em>no servers</em></td></tr>';
    body += `</tbody></table>`;
  } else {
    body = `<pre style="white-space:pre-wrap;font-family:var(--mono);font-size:11px;background:var(--panel2);padding:12px;border-radius:6px">${esc(readme.text || '')}</pre>`;
  }
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.innerHTML = `<div class="modal" style="max-width:640px"><h3>Plugins & MCP</h3>${tabs}${body}
    <div class="modal-buttons"><button class="btn-secondary" onclick="closeModal()">Close</button></div></div>`;
  $('modals').appendChild(m);
}
function switchPluginTab(tab) { currentPluginTab = tab; closeModal(); openPlugins(); }

async function importPlugin() {
  const inp = document.createElement('input');
  inp.type = 'file'; inp.accept = '.py';
  inp.onchange = async () => {
    const f = inp.files[0]; if (!f) return;
    const reader = new FileReader();
    reader.onload = async () => {
      const content = reader.result;
      const res = await api('/api/plugins/import', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({filename: f.name, content}),
      });
      if (res.ok) { closeModal(); openPlugins(); toast('Imported: ' + f.name); }
      else toast('Failed: ' + (res.error || 'unknown'));
    };
    reader.readAsText(f);
  };
  inp.click();
}
async function editPlugin(name) {
  const d = await api(`/api/plugins/source?name=${encodeURIComponent(name)}`);
  if (d.error) { toast('Failed to load source'); return; }
  closeModal();
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.innerHTML = `<div class="modal" style="max-width:720px">
    <h3>Edit plugin: ${esc(name)}</h3>
    <textarea id="plugin-editor" style="min-height:400px">${esc(d.source || '')}</textarea>
    <div class="modal-buttons">
      <button class="btn-secondary" onclick="closeModal()">Cancel</button>
      <button class="btn-primary" onclick="savePlugin('${esc(name)}')">Save & Reload</button>
    </div></div>`;
  $('modals').appendChild(m);
}
async function savePlugin(name) {
  const content = $('plugin-editor').value;
  const res = await api('/api/plugins/edit', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name, content}),
  });
  if (res.ok) { closeModal(); openPlugins(); toast('Saved & reloaded'); }
  else toast('Failed: ' + (res.error || 'unknown'));
}
async function deletePlugin(name) {
  if (!confirm(`Delete plugin "${name}"?`)) return;
  const res = await api('/api/plugins/delete', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name}),
  });
  if (res.ok) { closeModal(); openPlugins(); toast('Deleted'); }
  else toast('Failed: ' + (res.error || 'unknown'));
}
async function reloadPlugins() {
  await api('/api/plugins/reload', {method: 'POST'});
  closeModal(); openPlugins();
}
async function addMCPServer() {
  const name = prompt('Server name:'); if (!name) return;
  const command = prompt('Command:'); if (!command) return;
  const argsStr = prompt('Args (space-separated, optional):', '');
  const args = argsStr ? argsStr.split(/\s+/) : [];
  await api('/api/mcp/add', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name, command, args})});
  closeModal(); openPlugins();
}
async function editMCPServer(name, command) {
  const cmd = prompt('Command:', command || ''); if (cmd === null) return;
  const argsStr = prompt('Args (space-separated, optional):', '');
  const args = argsStr ? argsStr.split(/\s+/) : [];
  await api('/api/mcp/update', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name, command: cmd, args})});
  closeModal(); openPlugins();
}
async function delMCPServer(name) {
  if (!confirm(`Delete MCP server "${name}"?`)) return;
  await api('/api/mcp/delete', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name})});
  closeModal(); openPlugins();
}

// ── per-tool switches ───────────────────────────────────────────────────────
async function mcpTools(server) {
  const d = await api(`/api/mcp/tools?server=${encodeURIComponent(server)}`);
  const info = (d.servers || {})[server] || {tools: [], disabled: [], error: 'unknown server'};
  const off = new Set(info.disabled || []);
  let rows = '';
  if (info.error) {
    rows = `<p style="color:#f88;font-size:12px">Could not list tools: ${esc(info.error)}</p>`;
  } else if (!info.tools.length) {
    rows = `<p><em>This server advertises no tools.</em></p>`;
  } else {
    rows = '<div style="max-height:340px;overflow:auto;border:1px solid var(--border);border-radius:6px;padding:8px">';
    for (const t of info.tools) {
      const on = !off.has(t);
      rows += `<label style="display:flex;align-items:center;gap:8px;padding:3px 0;font-family:var(--mono);font-size:12px">
        <input type="checkbox" ${on ? 'checked' : ''} onchange="toggleMCPTool('${esc(server)}','${esc(t)}',!this.checked)">
        <span>${esc(t)}</span></label>`;
    }
    rows += '</div>';
  }
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.innerHTML = `<div class="modal" style="max-width:640px">
    <h3>Tools — ${esc(server)}</h3>
    <p style="font-size:12px">Untick a tool to stop sending it to the model on every request.
      ${info.tools.length} tool(s), ${off.size} switched off. Changes save immediately and survive a restart.</p>
    ${rows}
    <div class="modal-buttons">
      <button class="btn-secondary" onclick="mcpToolsAllOn('${esc(server)}')">✓ All on</button>
      <button class="btn-secondary" onclick="closeModal();openPlugins()">Back</button>
    </div></div>`;
  closeModal(); $('modals').appendChild(m);
}
async function toggleMCPTool(server, tool, disabled) {
  const res = await api('/api/mcp/tool_toggle', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({server, tool, disabled})});
  if (!res.ok) { toast('Failed: ' + (res.error || res.msg || 'unknown')); return; }
  toast(`${tool} → ${disabled ? 'OFF (not sent to the model)' : 'ON'}`);
}
async function mcpToolsAllOn(server) {
  const res = await api('/api/mcp/tools_clear', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({server})});
  if (res.ok) { toast('All tools on'); mcpTools(server); }
  else { toast('Failed: ' + (res.error || 'unknown')); }
}

async function openLearnings() {
  const d = await api('/api/learnings');
  const items = d.learnings || [];
  let body = `<p>${items.length} learned approaches. JMAK uses these to speed up similar future tasks.</p>`;
  if (items.length) {
    body += '<table><thead><tr><th>Input</th><th>Tools</th><th>Used</th><th></th></tr></thead><tbody>';
    for (const it of items.slice(0, 30)) {
      const tools = (it.tools || []).map(t => t.name).slice(0, 5).join(', ');
      body += `<tr>
        <td style="max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(it.input || '')}</td>
        <td><code style="font-size:10px">${esc(tools)}</code></td>
        <td>${it.use_count || 1}×</td>
        <td><button class="btn-danger btn-sm" onclick="deleteLearning('${esc(it.key || '')}')">🗑</button></td>
      </tr>`;
    }
    body += '</tbody></table>';
  }
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.innerHTML = `<div class="modal" style="max-width:720px">
    <h3>🧠 Learned Approaches</h3>${body}
    <div class="modal-buttons"><button class="btn-secondary" onclick="closeModal()">Close</button></div>
  </div>`;
  $('modals').appendChild(m);
}
async function deleteLearning(key) {
  if (!key) return;
  await api('/api/learnings/delete', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({key})});
  closeModal(); openLearnings();
}

async function openSchedules() {
  const d = await api('/api/schedules');
  const rows = (d.schedules || []).map(s => `<tr>
    <td>${esc(s.run_at.replace('T', ' ').slice(0, 16))}</td>
    <td>${esc(s.agent)}</td>
    <td>${esc(s.repeat)}</td>
    <td>${esc(s.status)}</td>
    <td><button class="btn-danger btn-sm" onclick="delSchedule('${s.id}')">✕</button></td>
  </tr>`).join('');
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.innerHTML = `<div class="modal" style="max-width:640px">
    <h3>Scheduled Tasks</h3>
    <table><thead><tr><th>When</th><th>Agent</th><th>Repeat</th><th>Status</th><th></th></tr></thead>
    <tbody>${rows || '<tr><td colspan="5"><em>no schedules</em></td></tr>'}</tbody></table>
    <div class="modal-buttons">
      <button class="btn-primary" onclick="newSchedule()">+ New</button>
      <button class="btn-secondary" onclick="closeModal()">Close</button>
    </div></div>`;
  $('modals').appendChild(m);
}
async function newSchedule() {
  const agent = prompt('Agent name:', 'macOS Auto-Pilot'); if (!agent) return;
  const input = prompt('Task input:'); if (!input) return;
  const when = prompt('When (YYYY-MM-DD HH:MM or "in 5m"):', 'in 5m'); if (!when) return;
  const repeat = prompt('Repeat: none / hourly / daily / weekly', 'none') || 'none';
  await api('/api/schedules/new', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({agent, input, run_at: when, repeat})});
  closeModal(); openSchedules();
}
async function delSchedule(id) {
  await api('/api/schedules/delete', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id})});
  closeModal(); openSchedules();
}

async function openConnect(status) {
  const already = $('connect-modal');
  if (already) return;
  if (!status) { try { status = await api('/api/status'); } catch (e) { status = {}; } }
  const d = status || {};
  const acc = d.acc === 'granted';
  const macNote = `<div class="conn-status ${acc ? 'conn-ok' : 'conn-wait'}" id="conn-now">` +
    (acc ? `Ready — JMAK can drive this Mac (${esc(d.device || 'Mac')} · ${esc(d.platform || 'macOS')} ${esc(d.os || d.windows || '')})`
         : `Accessibility is not granted — input, window control and UI dump will refuse.`) +
    `</div>`;
  const html = `<div class="modal">
    <h3>macOS setup</h3>
    ${macNote}
    <h4 style="margin:12px 0 4px;font-size:13px">What JMAK uses</h4>
    <ol id="conn-steps">
      <li><b>Accessibility</b> — the AX tree behind <code>ui_dump</code>, <code>find_element</code> and <code>click_text</code> (System Settings → Privacy &amp; Security → Accessibility)</li>
      <li><b>Screen Recording</b> — required by <code>screencapture</code> for <code>screenshot</code> / <code>read_screen</code></li>
      <li><b>cliclick + System Events</b> — mouse and keyboard automation (<code>brew install cliclick</code>)</li>
      <li><b>Vision OCR</b> — <code>read_screen</code> reads text with Apple's Vision framework (pyobjc)</li>
      <li><b>zsh</b> — the <code>shell</code> tool runs <code>/bin/zsh -lc</code></li>
    </ol>
    <div class="conn-row">
      <button class="btn-primary" id="perm-btn" onclick="checkRoot()">Re-check</button>
    </div>
    <div class="conn-status" id="root-result"></div>
    <div class="modal-buttons">
      <button class="btn-secondary" onclick="closeModal()">Close</button>
    </div>
  </div>`;
  const wrap = document.createElement('div');
  wrap.className = 'modal-bg'; wrap.id = 'connect-modal';
  wrap.innerHTML = html;
  $('modals').appendChild(wrap);
}

function connSet(id, text, cls) {
  const el = $(id); if (!el) return;
  el.textContent = text; el.className = 'conn-status' + (cls ? ' ' + cls : '');
}
function connBusy(btn, on, label) {
  const b = $(btn); if (!b) return;
  b.disabled = on;
  if (on) { b.dataset.label = b.textContent; b.textContent = label || '…'; }
  else if (b.dataset.label) { b.textContent = b.dataset.label; }
}

async function checkRoot() {
  connBusy('perm-btn', true, 'Checking…');
  connSet('root-result', 'Checking the automation backend…', 'conn-wait');
  const r = await api('/api/root/check');
  connBusy('perm-btn', false);
  if (r.acc) {
    connSet('root-result', '✓ Ready — JMAK can drive this PC.', 'conn-ok');
    toast('Automation backend ready');
  } else {
    connSet('root-result', '✕ ' + (r.error || 'UI Automation unavailable'), 'conn-bad');
  }
  await refreshStatus();
}

function closeModal() { try { stStopPoll(); } catch (e) {} const m = $('modals'); if (m.lastChild) m.removeChild(m.lastChild); syncBodyLock(); }

/* ── UPGRADE 1 — click OUTSIDE a pop-up / panel to close it ─────────────── */
/* Every modal lives in #modals as a full-screen .modal-bg with the dialog   */
/* inside it.  A click that lands on the dim background (not the dialog)     */
/* closes that pop-up — exactly like the ✕ / Close button.                    */
let _modalDownOnBg = null;
document.addEventListener('mousedown', function (ev) {
  const t = ev.target;
  _modalDownOnBg = (t && t.classList && t.classList.contains('modal-bg')) ? t : null;
}, true);
document.addEventListener('click', function (ev) {
  const t = ev.target;
  if (!t || !t.classList || !t.classList.contains('modal-bg')) return;
  if (_modalDownOnBg !== t) return;        // dragging text out of the dialog — ignore
  _modalDownOnBg = null;
  dismissModal(t);
}, true);

function dismissModal(bg) {
  if (!bg || !bg.parentNode) return;
  // A confirmation the agent is waiting for must still be answered — an
  // outside click means "no" / "skip", never a silent hang.
  const rid = bg.getAttribute('data-confirm-req');
  if (rid) {
    const kind = bg.getAttribute('data-confirm-kind') || 'yesno';
    answer(rid, kind === 'input' ? '' : (kind === 'choice' ? '' : false));
    return;
  }
  const wasConnect = bg.id === 'connect-modal';
  bg.parentNode.removeChild(bg);
  const left = $('modals') ? $('modals').children.length : 0;
  if (!left) { try { stStopPoll(); } catch (e) {} }
  if (wasConnect) { try { stStopPoll(); } catch (e) {} }
  syncBodyLock();
}

/* keep the page from scrolling behind an open pop-up (mobile) */
function syncBodyLock() {
  const m = $('modals');
  const open = !!(m && m.children.length);
  document.body.classList.toggle('modal-open', open);
}

/* Esc also closes the top pop-up (unless you are typing in a field) */
document.addEventListener('keydown', function (ev) {
  if (ev.key !== 'Escape') return;
  const m = $('modals'); if (!m || !m.children.length) return;
  const a = document.activeElement;
  if (a && (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA' || a.tagName === 'SELECT')) {
    if (a.closest && a.closest('#modals')) return;     // let the field handle Esc
  }
  dismissModal(m.lastElementChild);
});

/* ── UPGRADE 9 — light / dark theme ─────────────────────────────────────── */
let theme = 'dark';
function applyTheme(name, tellServer) {
  theme = (name === 'light') ? 'light' : 'dark';
  document.body.classList.toggle('light', theme === 'light');
  document.documentElement.style.colorScheme = theme;
  const b = $('theme-btn');
  if (b) { b.textContent = theme === 'light' ? '🌙 Dark' : '☀ Light';
           b.title = theme === 'light' ? 'Switch to the dark theme' : 'Switch to the light theme'; }
  try { localStorage.setItem('jmak-theme', theme); } catch (e) {}
  if (tellServer !== false)
    api('/api/settings', {method: 'POST', headers: {'Content-Type': 'application/json'},
                          body: JSON.stringify({theme: theme})});
}
function toggleTheme() { applyTheme(theme === 'light' ? 'dark' : 'light'); toast(theme === 'light' ? '☀ Light theme' : '🌙 Dark theme'); }
(function initTheme() {
  let t = '';
  try { t = localStorage.getItem('jmak-theme') || ''; } catch (e) {}
  applyTheme(t || 'dark', false);
})();

$('input').addEventListener('input', function() {
  this.style.height = 'auto';
  this.style.height = Math.min(this.scrollHeight, 180) + 'px';
});
$('input').addEventListener('keydown', function(e) {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); sendMessage(); }
});

// ===================== VOICE: speech-to-text & text-to-speech =====================
// STT uses the browser's native SpeechRecognition (highest accuracy, streaming,
// per-language). TTS uses speechSynthesis so it speaks with the device's own
// voice. Long replies are summarised *only* on this voice path.
let voiceSettings = {voice_enabled:true, voice_auto_send:false, stt_lang:'en-US', tts_lang:'en-US', tts_rate:1.0,
                     tts_pitch:1.0, tts_voice:'', auto_speak:true, summary_threshold:280};
let voiceMode = false;                 // speaker mode: speak every reply
let voiceLangs = [];                   // [{code,label}]
let recognition = null, listening = false, finalTranscript = '';
let voicesReady = false, allVoices = [];

const SR = window.SpeechRecognition || window.webkitSpeechRecognition || null;
const SS = window.speechSynthesis || null;

async function loadVoiceSettings() {
  try {
    const d = await api('/api/voice/languages');
    voiceLangs = d.languages || [];
    voiceSettings = Object.assign(voiceSettings, d.settings || {});
  } catch (e) {}
  if (SS) {
    allVoices = SS.getVoices();
    if (allVoices.length) voicesReady = true;
    SS.onvoiceschanged = () => { allVoices = SS.getVoices(); voicesReady = true; };
  }
  updateVoiceButtons();
}

function updateVoiceButtons() {
  const mic = $('mic-btn'), spk = $('speak-btn');
  if (!mic || !spk) return;
  mic.style.display = voiceSettings.voice_enabled ? '' : 'none';
  spk.style.display = voiceSettings.voice_enabled ? '' : 'none';
  mic.classList.toggle('voice-on', listening);
  mic.textContent = listening ? '⏹' : '🎤';
  mic.title = listening ? 'Stop listening' : 'Voice input (speech to text)';
  spk.classList.toggle('voice-on', voiceMode);
  spk.textContent = voiceMode ? '🔈' : '🔊';
  spk.title = voiceMode ? 'Voice mode ON — tap to stop speaking replies'
                        : 'Voice mode — speak replies';
  try { pttRender(); } catch (e) {}
}

function pickVoice() {
  if (!SS) return null;
  const want = (voiceSettings.tts_lang || 'en-US').toLowerCase();
  const vs = allVoices.length ? allVoices : SS.getVoices();
  if (voiceSettings.tts_voice) {
    const byName = vs.find(v => v.name === voiceSettings.tts_voice);
    if (byName) return byName;
  }
  const base = want.split('-')[0];
  // exact locale first, then language prefix, then any voice
  return vs.find(v => (v.lang || '').toLowerCase() === want)
      || vs.find(v => (v.lang || '').toLowerCase().replace('_','-').split('-')[0] === base)
      || vs.find(v => (v.lang || '').toLowerCase().startsWith(base))
      || vs[0] || null;
}

function speakText(text, isSummary) {
  if (!SS || !text) return;
  try { SS.cancel(); } catch (e) {}
  const utt = new SpeechSynthesisUtterance(text);
  utt.lang = voiceSettings.tts_lang || 'en-US';
  utt.rate = Math.max(0.5, Math.min(2, Number(voiceSettings.tts_rate) || 1));
  utt.pitch = Math.max(0, Math.min(2, Number(voiceSettings.tts_pitch) || 1));
  try { const v = pickVoice(); if (v) utt.voice = v; } catch (e) {}
  utt.onend = () => { updateVoiceButtons(); };
  SS.speak(utt);
  updateVoiceButtons();
}

// Speak a reply. If it's long, the server extracts a short summary (voice only).
async function speakReply(text) {
  if (!SS) { toast('Speech synthesis is not available in this browser'); return; }
  const t = (text || '').trim();
  if (!t) return;
  let toSay = t;
  try {
    const d = await api('/api/voice/summarize', {method:'POST',
      headers:{'Content-Type':'application/json'},
      body: JSON.stringify({text: t})});
    if (d && d.spoken) {
      toSay = d.spoken;
      if (d.summarized) toast('🔊 Speaking a summary (voice mode)');
    }
  } catch (e) {}
  speakText(toSay, false);
}

function toggleVoiceMode() {
  voiceMode = !voiceMode;
  if (!voiceMode && SS) { try { SS.cancel(); } catch (e) {} }
  updateVoiceButtons();
  toast(voiceMode ? '🔊 Voice mode ON — replies will be spoken' : '🔇 Voice mode OFF');
}

function toggleMic() {
  if (!SR) { toast('Speech recognition is not available in this browser'); return; }
  if (listening) { try { recognition.stop(); } catch (e) {} return; }
  try {
    recognition = new SR();
    recognition.lang = voiceSettings.stt_lang || 'en-US';
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    finalTranscript = '';
    const base = $('input').value;
    recognition.onstart = () => { listening = true; updateVoiceButtons();
      toast('🎤 Listening…'); };
    recognition.onresult = (ev) => {
      let interim = '';
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const r = ev.results[i];
        if (r.isFinal) finalTranscript += r[0].transcript;
        else interim += r[0].transcript;
      }
      $('input').value = (base ? base + ' ' : '') + (finalTranscript + interim).trim();
      $('input').dispatchEvent(new Event('input'));
    };
    recognition.onerror = (ev) => {
      listening = false; updateVoiceButtons();
      const m = { 'not-allowed':'Microphone permission denied', 'no-speech':'No speech detected',
                  'network':'Speech recognition needs a network connection',
                  'language-not-supported':'That language is not supported by this browser',
                  'service-not-allowed':'Speech service not allowed' }[ev.error] || ev.error;
      toast('🎤 ' + m);
    };
    recognition.onend = () => {
      listening = false; updateVoiceButtons();
      if (finalTranscript.trim()) {
        // auto-send what was dictated when the user enabled it (Settings ▸ Voice)
        const v = $('input').value.trim();
        if (v) {
          if (voiceSettings.voice_auto_send) {
            toast('🎤 ' + v.slice(0, 60) + ' — sending');
            sendMessage();
          } else {
            toast('🎤 Heard: ' + v.slice(0, 60));
          }
        }
      }
    };
    recognition.start();
  } catch (e) { toast('🎤 ' + e.message); }
}

async function saveVoiceSettings(patch) {
  voiceSettings = Object.assign(voiceSettings, patch || {});
  updateVoiceButtons();
  try { await api('/api/voice/settings', {method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify(patch || {})}); } catch (e) {}
}

// ══════════════════════════════════════════════════════════════════════════
// HOLD TO TALK  (push-to-talk)
//   Press & hold the 🎙 button (or the push-to-talk key) while you speak; when
//   you let go the microphone closes and the sentence becomes text.
//     • native window → the server records it with Apple Speech (ptt.py)
//     • browser tab   → the browser's own SpeechRecognition is used
//   "Send automatically on release" ON  → the message is sent the instant you
//   let go.  OFF → the text is left in the message box so you can edit it.
// ══════════════════════════════════════════════════════════════════════════
let ptt = {enabled: true, auto_send: true, key: '', key_pretty: '', native: false,
           recording: false, partial: '', seq: 0, final_seq: 0, last_text: '',
           error: '', hotkey: {state: 'off'}, engine: '', source: ''};
let pttHeld = false;         // the on-screen button is being held down
let pttKeyHeld = false;      // the keyboard push-to-talk key is down
let pttKeyWatch = false;     // listen for the key inside the window
let pttBaseInput = '';       // what was already typed when recording started
let pttLastFinalSeq = 0;     // last final transcript already handled
let pttBusy = false;         // a start/stop request is in flight
let pttStopPending = false;  // stop asked for while a start was still in flight
let pttLastError = '';       // last error we already showed
let pttKeyDraft = '';        // key being edited in the Settings dialog
let pttCapturing = false;    // Settings is recording the next key press
let pttRec = null, pttFinalText = '';   // browser-mode recognition

function pttPrettySpec(spec) {
  if (!spec) return 'not set';
  const MOD = {ctrl: 'Ctrl', alt: 'Option', shift: 'Shift', cmd: '⌘ Cmd'};
  const KEY = {space: 'Space', return: 'Return', escape: 'Esc', tab: 'Tab', delete: 'Delete',
               forwarddelete: 'Fn+Delete', pageup: 'Page Up', pagedown: 'Page Down',
               up: '↑', down: '↓', left: '←', right: '→'};
  return String(spec).split('+').map(x => x.trim()).filter(Boolean).map(p =>
    MOD[p] ? MOD[p] : (KEY[p] ? KEY[p] : (p.length === 1 ? p.toUpperCase()
      : p.charAt(0).toUpperCase() + p.slice(1)))).join(' + ');
}

function pttCodeToKey(code) {
  if (!code) return '';
  if (/^Key[A-Z]$/.test(code)) return code.slice(3).toLowerCase();
  if (/^Digit[0-9]$/.test(code)) return code.slice(5);
  if (/^F([1-9]|1[0-9]|20)$/.test(code)) return code.toLowerCase();
  const m = {Space:'space', Enter:'return', Escape:'escape', Tab:'tab', Backspace:'delete',
             Delete:'forwarddelete', ArrowUp:'up', ArrowDown:'down', ArrowLeft:'left',
             ArrowRight:'right', Minus:'-', Equal:'=', BracketLeft:'[', BracketRight:']',
             Backslash:'\\', Semicolon:';', Quote:"'", Comma:',', Period:'.', Slash:'/',
             Backquote:'`', Home:'home', End:'end', PageUp:'pageup', PageDown:'pagedown',
             Insert:'insert'};
  return m[code] || '';
}

// {ctrl, alt, shift, cmd} + key — the canonical order ptt.py expects
function pttSpecFromEvent(e) {
  const k = pttCodeToKey(e.code);
  if (!k) return '';
  const mods = [];
  if (e.ctrlKey) mods.push('ctrl');
  if (e.altKey) mods.push('alt');
  if (e.shiftKey) mods.push('shift');
  if (e.metaKey) mods.push('cmd');
  return mods.concat([k]).join('+');
}

function pttHotkeyNote() {
  const hk = ptt.hotkey || {};
  if (!ptt.native) return 'This window is a browser tab — the key only works while the tab is focused.';
  if (hk.state === 'running') return '✓ Global key active — it works while you are in any other app.';
  if (hk.state === 'no-permission') return '⚠ Needs Accessibility permission: System Settings → Privacy & Security → Accessibility → switch JMAK on.';
  if (hk.state === 'unavailable' || hk.state === 'error') return '⚠ Global key unavailable: ' + (hk.reason || hk.state);
  if (hk.state === 'off') return 'No push-to-talk key set.';
  return '';
}

function pttRender() {
  const b = $('ptt-btn'); if (!b) return;
  const show = !!(ptt.enabled && voiceSettings.voice_enabled);
  b.style.display = show ? 'inline-flex' : 'none';
  const on = !!(ptt.recording || pttHeld);
  b.classList.toggle('on', on);
  b.classList.toggle('armed', !on && !!ptt.key);
  b.textContent = on ? '⏺ Listening… release to finish' : '🎙 Hold to talk';
  b.title = on ? 'Release to stop and send'
               : ('Hold to talk — press and hold while you speak, then let go'
                  + (ptt.key ? ' (or hold ' + (ptt.key_pretty || ptt.key) + ' in any app)' : ''));
  const st = $('s-ptt-status'); if (st) st.textContent = pttHotkeyNote();
  pttKeyWatch = !ptt.native || !(ptt.hotkey && ptt.hotkey.state === 'running');
}

function pttShowPartial(text) {
  const el = $('input'); if (!el) return;
  const base = (pttBaseInput || '').trim();
  el.value = (base ? base + ' ' : '') + text;
  el.dispatchEvent(new Event('input'));
}

function pttHandleFinal(text, seq) {
  if (seq && seq <= pttLastFinalSeq) return;
  if (seq) pttLastFinalSeq = seq;
  const heard = String(text || '').trim();
  ptt.recording = false; pttRender();
  const base = (pttBaseInput || '').trim();
  pttBaseInput = '';
  if (!heard) { toast('🎙 Nothing was heard — try again'); return; }
  $('input').value = base ? base + ' ' + heard : heard;
  $('input').dispatchEvent(new Event('input'));
  if (ptt.auto_send) {
    toast('🎙 ' + heard.slice(0, 70) + (heard.length > 70 ? '…' : '') + ' — sending');
    sendMessage();
  } else {
    toast('🎙 Transcribed — edit it, then press Send');
    try { $('input').focus(); } catch (e) {}
  }
}

function pttApply(d) {
  if (!d || typeof d !== 'object') return;
  const wasRecording = ptt.recording;
  if (d.recording && !wasRecording) pttBaseInput = $('input').value;
  if (typeof d.native_window === 'boolean') ptt.native = d.native_window;
  Object.assign(ptt, d);
  if (d.recording && d.partial) pttShowPartial(d.partial);
  pttRender();
  if (d.final_seq && d.final_seq > pttLastFinalSeq) pttHandleFinal(d.last_text, d.final_seq);
  if (d.error && d.error !== pttLastError) { pttLastError = d.error; toast('🎙 ' + d.error); }
  if (!d.error) pttLastError = '';
}

async function pttPoll() {
  try {
    const d = await api('/api/ptt/state?seq=' + ptt.seq);
    if (d && d.ok) pttApply(d);
  } catch (e) {}
}

async function pttStart(source) {
  if (pttBusy) return;
  pttBusy = true;
  try {
    if (ptt.native) {
      pttBaseInput = $('input').value;
      pttHeld = true; pttRender();
      const r = await api('/api/ptt/down', {method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({source: source || 'ui'})});
      if (r && r.ok === false) { pttHeld = false; pttRender();
        toast('🎙 ' + (r.error || 'could not start the microphone')); }
    } else {
      await browserPttStart();
    }
  } finally {
    pttBusy = false;
    if (pttStopPending) { pttStopPending = false; pttStop(); }
  }
}

async function pttStop() {
  if (pttBusy) { pttStopPending = true; return; }
  pttBusy = true;
  try {
    if (ptt.native) {
      const r = await api('/api/ptt/up', {method: 'POST',
        headers: {'Content-Type': 'application/json'}, body: '{}'});
      if (typeof r.auto_send === 'boolean') ptt.auto_send = r.auto_send;
      if (r && r.ok) {
        if (r.final_seq && r.final_seq > pttLastFinalSeq) pttHandleFinal(r.text, r.final_seq);
      } else if (r && r.error) { toast('🎙 ' + r.error); }
    } else {
      await browserPttStop();
    }
  } finally {
    pttBusy = false; pttHeld = false; pttRender();
    if (pttStopPending) { pttStopPending = false; pttStop(); }
  }
}

// ---- browser-tab mode: the browser's own SpeechRecognition -----------------
async function browserPttStart() {
  if (!SR) { toast('🎙 Speech recognition is not available in this browser'); return; }
  if (pttRec) { try { pttRec.stop(); } catch (e) {} pttRec = null; }
  pttFinalText = '';
  pttBaseInput = $('input').value;
  try { recognition = new SR(); } catch (e) { toast('🎙 ' + e.message); return; }
  pttRec = new SR();
  pttRec.lang = voiceSettings.stt_lang || 'en-US';
  pttRec.continuous = true;
  pttRec.interimResults = true;
  pttRec.maxAlternatives = 1;
  pttRec.onresult = (ev) => {
    let interim = '';
    for (let i = ev.resultIndex; i < ev.results.length; i++) {
      const r = ev.results[i];
      if (r.isFinal) pttFinalText += r[0].transcript; else interim += r[0].transcript;
    }
    pttShowPartial((pttFinalText + interim).trim());
  };
  pttRec.onerror = (ev) => {
    const m = {'not-allowed': 'Microphone permission denied', 'no-speech': 'No speech detected',
               'network': 'Speech recognition needs a network connection'}[ev.error] || ev.error;
    toast('🎙 ' + m); ptt.recording = false; pttRender();
  };
  pttRec.onend = () => { };
  try { pttRec.start(); } catch (e) { toast('🎙 ' + e.message); return; }
  ptt.recording = true; pttHeld = true; pttRender();
  toast('🎙 Listening…');
}

async function browserPttStop() {
  const rec = pttRec;
  ptt.recording = false; pttRender();
  if (!rec) { pttHandleFinal('', 0); return; }
  const ended = new Promise(res => { rec.onend = () => res(); });
  try { rec.stop(); } catch (e) {}
  await Promise.race([ended, new Promise(r => setTimeout(r, 1200))]);
  pttRec = null;
  pttHandleFinal(pttFinalText, 0);
}

// ---- the on-screen hold button --------------------------------------------
(function wirePttButton() {
  const b = $('ptt-btn'); if (!b) return;
  b.addEventListener('pointerdown', function (ev) {
    ev.preventDefault();
    try { b.setPointerCapture(ev.pointerId); } catch (e) {}
    pttHeld = true; pttRender(); pttStart('button');
  });
  const end = function (ev) {
    if (!pttHeld) return;
    pttHeld = false;
    if (ev) { try { b.releasePointerCapture(ev.pointerId); } catch (e) {} }
    pttStop();
  };
  b.addEventListener('pointerup', end);
  b.addEventListener('pointercancel', end);
  window.addEventListener('pointerup', function () { if (pttHeld) end(); });
  window.addEventListener('blur', function () { if (pttHeld) end(); });
  b.addEventListener('dragstart', e => e.preventDefault());
})();

// ---- push-to-talk key inside the window (browser tab, or no global access) --
window.addEventListener('keydown', function (e) {
  if (pttCapturing || !pttKeyWatch || !ptt.key) return;
  const spec = pttSpecFromEvent(e);
  if (!spec || spec !== ptt.key) return;
  e.preventDefault();
  if (pttKeyHeld) return;
  pttKeyHeld = true; pttHeld = true; pttRender(); pttStart('key');
}, true);
window.addEventListener('keyup', function (e) {
  if (!pttKeyHeld) return;
  const k = (e.key || '').toLowerCase();
  const isMod = ['control', 'alt', 'shift', 'meta', 'os'].includes(k);
  const spec = pttSpecFromEvent(e);
  if (isMod || spec === ptt.key) {
    pttKeyHeld = false; pttHeld = false; pttStop();
  }
}, true);

// ---- Settings: record the key the user wants -------------------------------
function pttCaptureHandler(e) {
  if (!pttCapturing) return;
  const k = (e.key || '').toLowerCase();
  const isMod = ['control', 'alt', 'shift', 'meta', 'os', 'capslock'].includes(k);
  if (k === 'escape' && !e.ctrlKey && !e.altKey && !e.shiftKey && !e.metaKey) {
    e.preventDefault(); e.stopPropagation(); pttStopCapture(); return;
  }
  e.preventDefault(); e.stopPropagation();
  if (isMod) return;                       // wait for the real key
  const spec = pttSpecFromEvent(e);
  if (!spec) return;
  pttStopCapture();
  pttKeyDraft = spec;
  const inp = $('s-ptt-key');
  if (inp) { inp.value = pttPrettySpec(spec); inp.style.borderColor = ''; }
  toast('🎯 Push-to-talk key: ' + pttPrettySpec(spec) + ' — press Save Settings to apply');
}
function pttStartCapture() {
  pttCapturing = true;
  const inp = $('s-ptt-key');
  if (inp) { inp.value = 'Press the keys…'; inp.style.borderColor = 'var(--primary)'; }
  window.addEventListener('keydown', pttCaptureHandler, true);
  toast('🎯 Hold the modifiers and press the key (Esc to cancel)');
}
function pttStopCapture() {
  pttCapturing = false;
  window.removeEventListener('keydown', pttCaptureHandler, true);
  const inp = $('s-ptt-key');
  if (inp) { inp.value = pttPrettySpec(pttKeyDraft); inp.style.borderColor = ''; }
}
function pttClearKey() {
  pttStopCapture();
  pttKeyDraft = '';
  const inp = $('s-ptt-key'); if (inp) inp.value = 'not set';
  toast('🎯 Push-to-talk key cleared — press Save Settings to apply');
}

// ---- pushed from Python (ptt.py -> WebServer._ptt_notify) ------------------
window.__jmakPttPush = function (d) { try { pttApply(d); } catch (e) {} };

function pttInit() {
  pttPoll();
  setInterval(pttPoll, 260);
}


// ══════════════════════════════════════════════════════════════════════════
// STRATEGY MODE + JOURNAL  — ported from JMAK 2.4
// A strategy is an ORDERED list of steps.  While one is ACTIVE every run is
// gated by it: the agent must complete the steps in order, with evidence, and
// cannot finish while any step is pending — no step can be skipped.
// ══════════════════════════════════════════════════════════════════════════
let stData = {strategies: [], active: '', editing: null, journal: [], run: null};
let jdKind = 'all';

function stBlank() {
  return {id: '', name: '', description: '',
          steps: [{text: '', done_when: '', enabled: true}]};
}
function stCopy(o) { return JSON.parse(JSON.stringify(o)); }

async function stFetch() {
  const d = await api('/api/strategies');
  stData.strategies = d.strategies || [];
  stData.active = d.active || '';
  stData.journal = d.journal || [];
  stData.run = d.run || null;
}

async function refreshStrategyBadge() {
  try {
    const d = await api('/api/strategies');
    const b = $('strat-badge'); if (!b) return;
    const act = (d.strategies || []).find(s => s.id === d.active);
    if (act) {
      const r = d.run;
      let extra = '';
      if (r && r.strategy_id === act.id && r.total) extra = ' · ' + r.done + '/' + r.total;
      b.textContent = '🎯 ' + act.name + extra;
      b.style.display = 'inline-block';
    } else { b.style.display = 'none'; }
  } catch (e) {}
}

async function openStrategy() {
  await stFetch();
  await deskFetch();
  let edit = null;
  if (stData.editing && stData.editing.id)
    edit = stData.strategies.find(s => s.id === stData.editing.id) || null;
  if (!edit && stData.strategies.length) edit = stData.strategies[0];
  stData.editing = edit ? stCopy(edit) : stBlank();
  if (!stData.editing.steps || !stData.editing.steps.length)
    stData.editing.steps = [{text: '', done_when: '', enabled: true}];
  document.querySelectorAll('[data-strategy-modal]').forEach(el => el.remove());
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.setAttribute('data-strategy-modal', '1');
  m.innerHTML = `<div class="modal" style="max-width:860px">
    <h3>🎯 Trading section</h3>
    <p style="font-size:12px">Everything you trade with, in one place: your ordered playbook
    (<b>Steps</b>), the money rules (<b>Risk &amp; Target</b>), the <b>Signal terminal</b> and the
    <b>MT5</b> connection. While a strategy is <b>active</b>, every run is gated by it: the agent
    must complete the steps <b>in order</b>, with evidence, and cannot finish while any step is
    pending — a step can never be skipped.</p>
    <div class="chips" style="margin-bottom:8px">
      <button class="chip" data-sttab="steps" onclick="stSwitch('steps')">📋 Steps</button>
      <button class="chip" data-sttab="risktarget" onclick="stSwitch('risktarget')">🛡 Risk &amp; Target</button>
      <button class="chip" data-sttab="signals" onclick="stSwitch('signals')">📡 Signal terminal</button>
      <button class="chip" data-sttab="mt5" onclick="stSwitch('mt5')">🔌 MT5</button>
    </div>
    <div id="st-body"></div>
    <div class="modal-buttons"><button class="btn-secondary" onclick="closeModal()">Close</button></div>
  </div>`;
  $('modals').appendChild(m);
  stTab = 'steps';
  document.querySelectorAll('[data-sttab]').forEach(b => b.classList.toggle('active', b.getAttribute('data-sttab') === 'steps'));
  paintStrategy();
  stStartPoll();
}

function paintStrategy() {
  const box = $('st-body'); if (!box) return;
  // Risk and Target & Run are ONE section now ("Risk & Target").
  if (stTab === 'risk' || stTab === 'target' || stTab === 'risktarget') return paintRiskTarget(box);
  if (stTab === 'signals') return paintSignals(box);
  if (stTab === 'mt5') return paintMT5(box);
  const ed = stData.editing || stBlank();
  const opts = stData.strategies.map(s =>
    `<option value="${esc(s.id)}"${s.id === ed.id ? ' selected' : ''}>${esc(s.name)}${s.id === stData.active ? '  ✓ active' : ''}</option>`).join('');
  let h = `<label>Strategy</label>
    <select id="st-pick" onchange="stPick(this.value)">
      ${opts}
      <option value="__new__"${ed.id ? '' : ' selected'}>＋ New strategy…</option>
    </select>`;
  h += `<label>Name</label>
    <input type="text" id="st-name" value="${esc(ed.name || '')}" placeholder="e.g. Morning admin routine">
    <label>Description (optional)</label>
    <input type="text" id="st-desc" value="${esc(ed.description || '')}" placeholder="What this playbook is for">`;
  h += `<h4>Steps — the agent follows them in this order</h4>`;
  ed.steps.forEach((s, i) => {
    h += `<div class="step${s.enabled === false ? ' off' : ''}">
      <div class="num">${i + 1}</div>
      <div class="body">
        <input type="text" data-st="text" data-i="${i}" value="${esc(s.text || '')}" placeholder="Step ${i + 1} — what must be done">
        <input type="text" data-st="when" data-i="${i}" value="${esc(s.done_when || '')}" placeholder="Done when (optional) — the proof that this step is really finished">
        <div class="row2">
          <label class="check"><input type="checkbox" data-st="en" data-i="${i}"${s.enabled === false ? '' : ' checked'}> enabled</label>
          <button class="mini" onclick="stMove(${i}, -1)" title="Move up">↑ move up</button>
          <button class="mini" onclick="stMove(${i}, 1)" title="Move down">↓ move down</button>
          <button class="mini" onclick="stDelStep(${i})" title="Delete this step">✕ delete</button>
        </div>
      </div></div>`;
  });
  h += `<div style="display:flex;gap:6px;flex-wrap:wrap;margin:10px 0">
      <button class="btn-secondary btn-sm" onclick="stAddStep()">＋ Add step</button>
      <button class="btn-primary btn-sm" onclick="stSave()">💾 Save strategy</button>
    </div>`;
  h += `<h4>Run control</h4><div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">`;
  if (ed.id && ed.id === stData.active) {
    h += `<button class="btn-danger btn-sm" onclick="stDeactivate()">■ Deactivate</button>
          <span class="tiny" style="color:var(--success)">✓ ACTIVE — every run is gated by this strategy</span>`;
  } else if (ed.id) {
    h += `<button class="btn-primary btn-sm" onclick="stActivate()">▶ Activate this strategy</button>
          <span class="tiny">When active, every run must complete these steps in order</span>`;
  } else {
    h += `<span class="tiny">Save the strategy first, then activate it.</span>`;
  }
  h += `</div>`;
  if (ed.id)
    h += `<div style="margin-top:8px"><button class="btn-secondary btn-sm" onclick="stDelete()">🗑 Delete this strategy</button></div>`;
  if (stData.run && stData.run.total) {
    const r = stData.run;
    h += `<h4>Last run — ${esc(r.strategy_name || '')} (${r.done}/${r.total})</h4>`;
    r.steps.forEach(s => {
      const mk = s.status === 'done' ? '☑' : (s.status === 'failed' ? '✗' : '☐');
      h += `<div class="jrow"><span>${mk}</span><span>${s.id}. ${esc(s.text)}</span>
            <span class="tiny">${esc(s.evidence || s.reason || '')}</span></div>`;
    });
  }
  h += `<h4>Strategy journal</h4>`;
  if (!stData.journal.length) h += `<div class="tiny">Nothing journaled yet.</div>`;
  stData.journal.forEach(e => {
    h += `<div class="jrow"><span class="jt">${esc((e.time || '').slice(5, 16))}</span>
          <span class="je">${esc(e.event || '')}</span><span>${esc(e.line || '')}</span></div>`;
  });
  box.innerHTML = h;
}

function stSync() {
  const ed = stData.editing; if (!ed) return;
  const nm = $('st-name'); if (nm) ed.name = nm.value;
  const ds = $('st-desc'); if (ds) ed.description = ds.value;
  document.querySelectorAll('#st-body [data-st]').forEach(el => {
    const i = parseInt(el.dataset.i, 10);
    const st = ed.steps[i]; if (!st) return;
    if (el.dataset.st === 'text') st.text = el.value;
    else if (el.dataset.st === 'when') st.done_when = el.value;
    else if (el.dataset.st === 'en') st.enabled = el.checked;
  });
}
function stPick(id) {
  stSync();
  if (id === '__new__') stData.editing = stBlank();
  else {
    const s = stData.strategies.find(x => x.id === id);
    stData.editing = s ? stCopy(s) : stBlank();
  }
  if (!stData.editing.steps || !stData.editing.steps.length)
    stData.editing.steps = [{text: '', done_when: '', enabled: true}];
  paintStrategy();
}
function stAddStep() {
  stSync(); stData.editing.steps.push({text: '', done_when: '', enabled: true}); paintStrategy();
}
function stDelStep(i) {
  stSync(); stData.editing.steps.splice(i, 1);
  if (!stData.editing.steps.length) stData.editing.steps.push({text: '', done_when: '', enabled: true});
  paintStrategy();
}
function stMove(i, d) {
  stSync();
  const a = stData.editing.steps, j = i + d;
  if (j < 0 || j >= a.length) return;
  const t = a[i]; a[i] = a[j]; a[j] = t;
  paintStrategy();
}

async function stSave() {
  stSync();
  const d = await api('/api/strategies/save', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(stData.editing)});
  if (!d.ok) { toast('✕ ' + (d.error || 'could not save')); return; }
  await stFetch();
  stData.editing = stCopy(d.strategy);
  toast('💾 Saved — ' + d.strategy.steps.length + ' step(s)' +
        (d.build_job ? ' · JMAK is writing the scanner script for the Traders Bot…' : ''));
  paintStrategy(); refreshStrategyBadge();
}
async function stActivate() {
  stSync();
  const d = await api('/api/strategies/activate', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id: stData.editing.id || ''})});
  if (!d.ok) { toast('✕ ' + (d.error || 'could not activate')); return; }
  await stFetch(); paintStrategy(); refreshStrategyBadge();
  toast('🎯 Strategy ACTIVE — every run is now gated by it');
}
async function stDeactivate() {
  const d = await api('/api/strategies/activate', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: ''})});
  if (!d.ok) { toast('✕ ' + (d.error || 'could not deactivate')); return; }
  await stFetch(); paintStrategy(); refreshStrategyBadge();
  toast('Strategy OFF — runs are not gated any more');
}
async function stDelete() {
  if (!stData.editing.id) return;
  if (!window.confirm('Delete this strategy and all of its steps?')) return;
  const d = await api('/api/strategies/delete', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: stData.editing.id})});
  if (!d.ok) { toast('✕ ' + (d.message || 'delete failed')); return; }
  stData.editing = null;
  await stFetch();
  stData.editing = stData.strategies.length ? stCopy(stData.strategies[0]) : stBlank();
  if (!stData.editing.steps || !stData.editing.steps.length)
    stData.editing.steps = [{text: '', done_when: '', enabled: true}];
  paintStrategy(); refreshStrategyBadge(); toast('🗑 Deleted');
}

// ── TRADING DESK — risk manager · profit target · signal terminal ──────────
// Ported from the JMAK 2.4 desk.  The risk rules are ENFORCED by the
// terminal (an order that breaks one is refused before it reaches MT5) and
// every trade the agent takes is posted to the signal terminal.
let stTab = 'steps';
let stDesk = {risk: {}, target: {}, loop: {}, signals: [], stats: {}, account: {}, mt5: {}};
let stTimer = null;

async function deskFetch() {
  const d = await api('/api/desk');
  if (d && !d.error) Object.assign(stDesk, d);
  const mt = await api('/api/mt5');
  if (mt && !mt.error) stDesk.mt5 = mt;
}

function stSwitch(tab) {
  stSync();
  stTab = tab;
  document.querySelectorAll('[data-sttab]').forEach(b => {
    b.classList.toggle('active', b.getAttribute('data-sttab') === tab);
  });
  paintStrategy();
  if (tab !== 'steps') deskLiveRefresh();
}

function stStartPoll() {
  stStopPoll();
  stTimer = setInterval(() => {
    if (!$('st-body')) { stStopPoll(); return; }
    if (stTab !== 'steps') deskLiveRefresh();
  }, 3000);
}
function stStopPoll() { if (stTimer) { clearInterval(stTimer); stTimer = null; } }

async function deskLiveRefresh() {
  const d = await api('/api/desk');
  if (d && !d.error) {
    stDesk.loop = d.loop || {}; stDesk.signals = d.signals || [];
    stDesk.stats = d.stats || {}; stDesk.account = d.account || {};
  }
  const live = $('dk-live'); if (live) live.innerHTML = dkLiveHTML();
  const sigs = $('dk-sigs'); if (sigs) sigs.innerHTML = dkSignalRows() + '';
  const mt = await api('/api/mt5');
  if (mt && !mt.error) { stDesk.mt5 = mt; const b = $('dk-mt5'); if (b) b.innerHTML = dkMt5HTML(); }
}

// ---- helpers ---------------------------------------------------------------
function dkNum(id) { const e = $(id); const v = e ? parseFloat(e.value) : NaN; return isNaN(v) ? 0 : v; }
function dkChk(id) { const e = $(id); return !!(e && e.checked); }
function dkCell(label, html, hint) {
  return `<div class="dk-cell"><label>${label}</label>${html}${hint ? `<span class="tiny">${hint}</span>` : ''}</div>`;
}
function dkIn(prefix, key, val, step, min) {
  return `<input type="number" id="${prefix}-${key}" step="${step || 'any'}"${min != null ? ` min="${min}"` : ''} value="${val == null ? '' : esc(val)}">`;
}

// ---- live status -----------------------------------------------------------
function dkAccLine() {
  const l = stDesk.loop || {}, acc = stDesk.account || {};
  const eq = (acc.ok && acc.equity != null) ? acc.equity : l.equity;
  if (eq == null) return 'account: not connected';
  return `equity ${Number(eq).toFixed(2)} ${acc.currency || l.currency || ''}` +
         (acc.positions != null ? ` · ${acc.positions} open trade(s)` : '');
}

function dkLiveHTML() {
  const l = stDesk.loop || {};
  const st = stDesk.stats || {};
  let h = `<div class="tiny" style="margin:6px 0">${esc(dkAccLine())}</div>`;
  if (l.running) {
    h += `<div class="dk-run">
      <div><b>▶ RUNNING</b> — run ${esc(l.run_id || '')} · strategy “${esc(l.strategy_name || '')}”</div>
      <div>target <b>${l.kind === 'amount' ? ('+' + l.value + ' ' + (l.currency || '')) : ('+' + l.value + '%')}</b>
        · progress <b>${l.profit_pct == null ? '—' : (l.profit_pct >= 0 ? '+' : '') + Number(l.profit_pct).toFixed(2) + '%'}</b>
        · trades ${l.trades || 0}${l.max_trades ? ' / ' + l.max_trades : ' (no cap)'}</div>
      <div class="tiny">${esc(l.phase || '')}${l.last_run_seconds ? ' · last run ' + l.last_run_seconds + 's' : ''}${l.iterations ? ' · round ' + l.iterations : ''}</div>
      ${l.last_error ? `<div class="tiny" style="color:var(--danger)">${esc(l.last_error)}</div>` : ''}
    </div>`;
  } else {
    const why = l.reason ? ` · last stop: ${esc(l.reason)}` : '';
    h += `<div class="tiny">■ desk idle${why}${l.run_id ? ' · last run ' + esc(l.run_id) + (l.profit_pct == null ? '' : ' · ' + Number(l.profit_pct).toFixed(2) + '%') : ''}</div>`;
  }
  h += `<div class="tiny" style="margin-top:4px">signals: ${st.trades_total || 0} trade(s)
        · today ${st.trades_today || 0} · last hour ${st.trades_hour || 0}
        · refused ${st.rejected || 0}</div>`;
  return h;
}

// ---- RISK & TARGET — ONE section, written in plain English (UPGRADE 5) ----
// Risk and "Target & Run" used to be two separate tabs.  They are one now and
// every label says what it does in everyday words.  The field ids and the
// numbers sent to the server are EXACTLY the same as before — only the words
// around them changed.
function dkPlainSummary() {
  const r = stDesk.risk || {}, t = stDesk.target || {};
  const eq = (stDesk.account && stDesk.account.equity) || (stDesk.loop || {}).equity || 0;
  const risk = dkNum('rk-risk_per_trade_pct') || r.risk_per_trade_pct || 0;
  const sl = dkNum('rk-sl_pct') || r.sl_pct || 0;
  const tp = dkNum('rk-tp_pct') || r.tp_pct || 0;
  const rr = sl > 0 ? (tp / sl) : 0;
  const goal = dkNum('tg-value') || t.value || 0;
  const kind = ($('tg-kind') || {}).value || t.kind || 'percent';
  const money = eq > 0 ? `$${(eq * risk / 100).toFixed(2)}` : 'that % of your balance';
  let out = `<b>In plain words:</b> on every trade you risk about <b>${money}</b>. ` +
    `The trade closes itself if price goes ${sl}% against you (your <b>stop loss</b>) ` +
    `or when it is ${tp}% in your favour (your <b>take profit</b>) — that is ` +
    `<b>${rr.toFixed(2)}×</b> your risk. `;
  if (t.enabled !== false && goal)
    out += `Your goal is <b>${kind === 'amount' ? ('+' + goal + ' ' + ((stDesk.account || {}).currency || '')) : ('+' + goal + '% of your balance')}</b>` +
           (t.max_trades ? `, and JMAK stops after ${t.max_trades} trade(s).` : ', and JMAK keeps going until you press ■ STOP.');
  else out += `The profit goal is switched off — JMAK will only trade when you press ▶ RUN NOW.`;
  return out;
}

function paintRiskTarget(box) {
  const r = stDesk.risk || {}, t = stDesk.target || {};
  const entry = [['market', 'Right now (market order)'], ['limit', 'Wait for a better price (limit order)']]
    .map(k => `<option value="${k[0]}"${(r.entry_mode || 'market') === k[0] ? ' selected' : ''}>${k[1]}</option>`).join('');
  const kinds = [['percent', 'Percent of my balance (%)'], ['amount', 'A fixed amount of cash']]
    .map(p => `<option value="${p[0]}"${(t.kind || 'percent') === p[0] ? ' selected' : ''}>${p[1]}</option>`).join('');
  const inp = (id, val, step, min) =>
    `<input type="number" id="${id}" step="${step || 'any'}"${min != null ? ` min="${min}"` : ''} value="${val == null ? '' : esc(val)}" oninput="dkSumRefresh()">`;

  box.innerHTML = `
    <div class="dk-run" style="margin-bottom:12px">
      <b>🛡 Risk &amp; Target</b> — the two things that decide how much you make or lose.
      Everything here is written in plain English. Change a number and the sentence at the
      bottom explains what it means.
    </div>

    <label class="check" style="margin:6px 0">
      <input type="checkbox" id="rk-enabled"${r.enabled ? ' checked' : ''} onchange="dkSumRefresh()">
      <span><b>Protect my account</b> — JMAK must obey every rule below. An order that would
      break a rule is refused before it reaches MetaTrader.</span>
    </label>

    <h4>1 · Risk — how much you can lose on ONE trade</h4>
    <div class="dk-grid">
      ${dkCell('Money at risk per trade (%)',
        inp('rk-risk_per_trade_pct', r.risk_per_trade_pct, '0.01', 0),
        'If your balance is $1,000 and you type 1, you risk about $10 on a trade')}
      ${dkCell('Stop loss size (%)',
        inp('rk-sl_pct', r.sl_pct, '0.01', 0),
        'How far price may move against you before the trade closes itself')}
      ${dkCell('Take profit size (%)',
        inp('rk-tp_pct', r.tp_pct, '0.01', 0),
        'How far price must move in your favour before the trade closes itself')}
    </div>

    <h4>2 · Which trades are good enough to take</h4>
    <div class="dk-grid">
      ${dkCell('Profit must be at least this many times the risk',
        inp('rk-min_rr', r.min_rr, '0.1', 0),
        '1.5 means: risk 10 to try to make 15. Smaller than 1 = not worth it')}
      ${dkCell('How to enter the trade', `<select id="rk-entry_mode">${entry}</select>`,
        'Right now = buy/sell immediately. Wait = leave an order at a better price')}
      ${dkCell('Wait for a better price — how far (%)',
        inp('rk-entry_offset_pct', r.entry_offset_pct, '0.01', 0),
        'Only used when you pick "wait for a better price"')}
    </div>
    <label class="check"><input type="checkbox" id="rk-require_sl"${r.require_sl ? ' checked' : ''}>
      <span>Every trade must have a <b>stop loss</b> (the safety net)</span></label>
    <label class="check"><input type="checkbox" id="rk-require_tp"${r.require_tp ? ' checked' : ''}>
      <span>Every trade must have a <b>take profit</b> (the goal line)</span></label>

    <h4>3 · How many trades, and how often</h4>
    <div class="dk-grid">
      ${dkCell('Maximum trades open at the same time',
        inp('rk-max_open_trades', r.max_open_trades, '1', 1), 'Keeps everything from piling up')}
      ${dkCell('Maximum trades per day', inp('rk-max_trades_per_day', r.max_trades_per_day, '1', 1))}
      ${dkCell('Maximum trades per hour', inp('rk-max_trades_per_hour', r.max_trades_per_hour, '1', 1))}
      ${dkCell('Wait this many minutes after a trade',
        inp('rk-cooldown_minutes', r.cooldown_minutes, '1', 0), 'A pause, so JMAK does not overtrade')}
      ${dkCell('Biggest trade allowed (lots)',
        inp('rk-max_lot', r.max_lot, '0.01', 0), 'The largest position size JMAK may open')}
    </div>

    <h4>4 · Emergency brakes</h4>
    <div class="dk-grid">
      ${dkCell('Stop for the day if I lose this much %',
        inp('rk-max_daily_loss_pct', r.max_daily_loss_pct, '0.1', 0), '0 = switched off')}
      ${dkCell('Stop if my balance drops this much % from its best',
        inp('rk-max_drawdown_pct', r.max_drawdown_pct, '0.1', 0), 'Protects the profits you already made')}
    </div>

    <h4>5 · Target — where you want to get to</h4>
    <div class="tiny" style="margin-bottom:8px">JMAK hands your ACTIVE strategy to the agent again and
    again until this goal is reached — or until you press STOP. There is no limit unless you set one.</div>
    <label class="check" style="margin:6px 0"><input type="checkbox" id="tg-enabled"${t.enabled ? ' checked' : ''} onchange="dkSumRefresh()">
      <span><b>Keep trading until I reach my goal</b></span></label>
    <div class="dk-grid">
      ${dkCell('Measure the goal in', `<select id="tg-kind" onchange="dkSumRefresh()">${kinds}</select>`)}
      ${dkCell('My goal (profit target)',
        inp('tg-value', t.value, '0.01', 0), '% of the balance you start with, or a cash amount')}
      ${dkCell('Stop after this many trades',
        inp('tg-max_trades', t.max_trades, '1', 0), '0 = no limit — runs until you press STOP')}
      ${dkCell('Emergency stop: lose no more than this (%)',
        inp('tg-max_loss_pct', t.max_loss_pct, '0.1', 0), '0 = switched off')}
      ${dkCell('Check the trade every … seconds',
        inp('tg-poll_seconds', t.poll_seconds, '1', 1))}
      ${dkCell('Pause … seconds between trades',
        inp('tg-between_trades_seconds', t.between_trades_seconds, '1', 0))}
    </div>
    ${dkCell('Anything else JMAK should know? (optional)',
             `<input type="text" id="tg-message" value="${esc(t.message || '')}" placeholder="e.g. only trade during the London session">`)}

    <div id="dk-plain" class="dk-run" style="margin:10px 0">${dkPlainSummary()}</div>

    <div style="display:flex;gap:8px;flex-wrap:wrap;margin:12px 0">
      <button class="btn-primary btn-sm" onclick="dkSaveRiskTarget()">💾 Save Risk &amp; Target</button>
      <button class="btn-primary" onclick="dkRunNow()">▶ RUN NOW</button>
      <button class="btn-danger" onclick="dkStop()">■ STOP</button>
    </div>
    <div id="dk-live"></div>`;
  const live = $('dk-live'); if (live) live.innerHTML = dkLiveHTML();
}

function dkSumRefresh() {
  const p = $('dk-plain'); if (p) p.innerHTML = dkPlainSummary();
  const live = $('dk-live'); if (live) live.innerHTML = dkLiveHTML();
}

// saves BOTH halves of the merged section in one go (same endpoints as before)
async function dkSaveRiskTarget() {
  const riskPayload = {
    enabled: dkChk('rk-enabled'), entry_mode: ($('rk-entry_mode') || {}).value || 'market',
    entry_offset_pct: dkNum('rk-entry_offset_pct'), sl_pct: dkNum('rk-sl_pct'),
    tp_pct: dkNum('rk-tp_pct'), risk_per_trade_pct: dkNum('rk-risk_per_trade_pct'),
    min_rr: dkNum('rk-min_rr'), max_open_trades: dkNum('rk-max_open_trades'),
    max_trades_per_day: dkNum('rk-max_trades_per_day'), max_trades_per_hour: dkNum('rk-max_trades_per_hour'),
    cooldown_minutes: dkNum('rk-cooldown_minutes'), max_daily_loss_pct: dkNum('rk-max_daily_loss_pct'),
    max_drawdown_pct: dkNum('rk-max_drawdown_pct'), max_lot: dkNum('rk-max_lot'),
    require_sl: dkChk('rk-require_sl'), require_tp: dkChk('rk-require_tp')
  };
  const targetPayload = {
    enabled: dkChk('tg-enabled'), kind: ($('tg-kind') || {}).value || 'percent',
    value: dkNum('tg-value'), max_trades: dkNum('tg-max_trades'),
    max_loss_pct: dkNum('tg-max_loss_pct'), poll_seconds: dkNum('tg-poll_seconds'),
    between_trades_seconds: dkNum('tg-between_trades_seconds'),
    message: ($('tg-message') || {}).value || ''
  };
  const a = await api('/api/desk/risk', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                         body: JSON.stringify(riskPayload)});
  const b = await api('/api/desk/target', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                           body: JSON.stringify(targetPayload)});
  if (a && a.ok) stDesk.risk = a.risk;
  if (b && b.ok) stDesk.target = b.target;
  if (a && a.ok && b && b.ok) { toast('🛡 Risk & Target saved'); paintStrategy(); }
  else toast('Could not save — try again');
}

// ---- RISK panel ------------------------------------------------------------
function paintRisk(box) {
  const r = stDesk.risk || {};
  const entry = ['market', 'limit'].map(k => `<option value="${k}"${(r.entry_mode || 'market') === k ? ' selected' : ''}>${k}</option>`).join('');
  box.innerHTML = `
    <div class="tiny">These limits are enforced by the terminal: an order that breaks one is
    refused before it reaches MetaTrader. Changing them here changes what the agent may do.</div>
    <label class="check" style="margin:8px 0"><input type="checkbox" id="rk-enabled"${r.enabled ? ' checked' : ''}> enforce the risk rules on every trade</label>
    <div class="dk-grid">
      ${dkCell('Entry mode', `<select id="rk-entry_mode">${entry}</select>`, 'market = now · limit = offset away')}
      ${dkCell('Entry offset %', dkIn('rk', 'entry_offset_pct', r.entry_offset_pct, '0.01', 0), 'limit orders only')}
      ${dkCell('Stop loss %', dkIn('rk', 'sl_pct', r.sl_pct, '0.01', 0), '% of the entry price')}
      ${dkCell('Take profit %', dkIn('rk', 'tp_pct', r.tp_pct, '0.01', 0), '% of the entry price')}
      ${dkCell('Risk per trade %', dkIn('rk', 'risk_per_trade_pct', r.risk_per_trade_pct, '0.01', 0), '% of equity')}
      ${dkCell('Min R:R', dkIn('rk', 'min_rr', r.min_rr, '0.1', 0), 'reward : risk')}
      ${dkCell('Max open trades', dkIn('rk', 'max_open_trades', r.max_open_trades, '1', 1))}
      ${dkCell('Max trades / day', dkIn('rk', 'max_trades_per_day', r.max_trades_per_day, '1', 1))}
      ${dkCell('Max trades / hour', dkIn('rk', 'max_trades_per_hour', r.max_trades_per_hour, '1', 1))}
      ${dkCell('Cooldown (min)', dkIn('rk', 'cooldown_minutes', r.cooldown_minutes, '1', 0), 'after a trade')}
      ${dkCell('Daily loss stop %', dkIn('rk', 'max_daily_loss_pct', r.max_daily_loss_pct, '0.1', 0), '0 = off')}
      ${dkCell('Max drawdown %', dkIn('rk', 'max_drawdown_pct', r.max_drawdown_pct, '0.1', 0), 'from the equity peak')}
      ${dkCell('Max lot', dkIn('rk', 'max_lot', r.max_lot, '0.01', 0))}
    </div>
    <label class="check"><input type="checkbox" id="rk-require_sl"${r.require_sl ? ' checked' : ''}> a stop loss is required</label>
    <label class="check"><input type="checkbox" id="rk-require_tp"${r.require_tp ? ' checked' : ''}> a take profit is required</label>
    <div style="margin-top:10px"><button class="btn-primary btn-sm" onclick="dkSaveRisk()">💾 Save risk settings</button></div>`;
}

async function dkSaveRisk() {
  const payload = {
    enabled: dkChk('rk-enabled'), entry_mode: ($('rk-entry_mode') || {}).value || 'market',
    entry_offset_pct: dkNum('rk-entry_offset_pct'), sl_pct: dkNum('rk-sl_pct'),
    tp_pct: dkNum('rk-tp_pct'), risk_per_trade_pct: dkNum('rk-risk_per_trade_pct'),
    min_rr: dkNum('rk-min_rr'), max_open_trades: dkNum('rk-max_open_trades'),
    max_trades_per_day: dkNum('rk-max_trades_per_day'), max_trades_per_hour: dkNum('rk-max_trades_per_hour'),
    cooldown_minutes: dkNum('rk-cooldown_minutes'), max_daily_loss_pct: dkNum('rk-max_daily_loss_pct'),
    max_drawdown_pct: dkNum('rk-max_drawdown_pct'), max_lot: dkNum('rk-max_lot'),
    require_sl: dkChk('rk-require_sl'), require_tp: dkChk('rk-require_tp')
  };
  const d = await api('/api/desk/risk', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                          body: JSON.stringify(payload)});
  if (d && d.ok) { stDesk.risk = d.risk; toast('🛡 Risk settings saved'); paintStrategy(); }
  else toast('Could not save the risk settings');
}

// ---- PROFIT TARGET + RUN NOW / STOP ---------------------------------------
function paintTarget(box) {
  const t = stDesk.target || {};
  const kinds = [['percent', 'percent of equity'], ['amount', 'cash amount']]
    .map(p => `<option value="${p[0]}"${(t.kind || 'percent') === p[0] ? ' selected' : ''}>${p[1]}</option>`).join('');
  box.innerHTML = `
    <div class="tiny">The desk hands your ACTIVE strategy to the agent again and again until this
    target is reached — or until you press STOP. There is no cap unless you set one.</div>
    <label class="check" style="margin:8px 0"><input type="checkbox" id="tg-enabled"${t.enabled ? ' checked' : ''}> profit target on</label>
    <div class="dk-grid">
      ${dkCell('Target type', `<select id="tg-kind">${kinds}</select>`)}
      ${dkCell('Profit target', dkIn('tg', 'value', t.value, '0.01', 0), '% of the starting equity, or account currency')}
      ${dkCell('Max trades', dkIn('tg', 'max_trades', t.max_trades, '1', 0), '0 = no cap — runs until STOP')}
      ${dkCell('Max loss %', dkIn('tg', 'max_loss_pct', t.max_loss_pct, '0.1', 0), '0 = off')}
      ${dkCell('Poll (s)', dkIn('tg', 'poll_seconds', t.poll_seconds, '1', 1), 'while a trade is open')}
      ${dkCell('Pause between runs (s)', dkIn('tg', 'between_trades_seconds', t.between_trades_seconds, '1', 0))}
    </div>
    ${dkCell('Extra instruction for every run (optional)',
             `<input type="text" id="tg-message" value="${esc(t.message || '')}" placeholder="e.g. only trade the London session">`)}
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin:10px 0">
      <button class="btn-primary btn-sm" onclick="dkSaveTarget()">💾 Save target</button>
      <button class="btn-primary" onclick="dkRunNow()">▶ RUN NOW</button>
      <button class="btn-danger" onclick="dkStop()">■ STOP</button>
    </div>
    <div id="dk-live"></div>`;
  const live = $('dk-live'); if (live) live.innerHTML = dkLiveHTML();
}

async function dkSaveTarget() {
  const payload = {
    enabled: dkChk('tg-enabled'), kind: ($('tg-kind') || {}).value || 'percent',
    value: dkNum('tg-value'), max_trades: dkNum('tg-max_trades'),
    max_loss_pct: dkNum('tg-max_loss_pct'), poll_seconds: dkNum('tg-poll_seconds'),
    between_trades_seconds: dkNum('tg-between_trades_seconds'),
    message: ($('tg-message') || {}).value || ''
  };
  const d = await api('/api/desk/target', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                            body: JSON.stringify(payload)});
  if (d && d.ok) { stDesk.target = d.target; toast('🎯 Profit target saved'); paintStrategy(); }
  else toast('Could not save the target');
}

async function dkRunNow() {
  toast('▶ starting the desk run…');
  const d = await api('/api/desk/run', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                         body: JSON.stringify({})});
  if (d && d.ok) { stDesk.loop = d.loop || {}; toast('▶ ' + (d.message || 'RUN NOW')); }
  else toast('⚠ ' + ((d && (d.error || d.message)) || 'could not start'));
  paintStrategy();
}

async function dkStop() {
  const d = await api('/api/desk/stop', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                          body: JSON.stringify({})});
  if (d && d.ok) { stDesk.loop = d.loop || {}; toast('■ Desk stopped'); }
  paintStrategy();
}

// ---- SIGNAL TERMINAL -------------------------------------------------------
function dkSignalLine(s) {
  const k = s.kind || '', sym = s.symbol || '', side = s.side || '', v = s.volume;
  const ok = (s.status || '') === 'posted';
  const ic = ok ? '🟢' : '🔴';
  if (k === 'market' || k === 'pending') {
    const b = [`${ic} ${side} ${sym}`.trim()];
    if (v) b.push(v + ' lot');
    if (s.price) b.push('@' + s.price);
    if (s.sl) b.push('SL ' + s.sl);
    if (s.tp) b.push('TP ' + s.tp);
    if (s.rr) b.push('R:R ' + s.rr);
    if (s.ticket) b.push('#' + s.ticket);
    if (!ok && s.message) b.push('— ' + String(s.message).slice(0, 140));
    return b.join('  ');
  }
  const lab = {modify: '🛠 modify', close: '⛔ close', cancel: '🚫 cancel'}[k] || k;
  const b = [lab];
  if (s.ticket) b.push('#' + s.ticket);
  if (s.sl) b.push('SL ' + s.sl);
  if (s.tp) b.push('TP ' + s.tp);
  if (!ok && s.message) b.push('— ' + String(s.message).slice(0, 140));
  return b.join('  ');
}

function dkSignalRows() {
  const rows = stDesk.signals || [];
  if (!rows.length) return '<div class="tiny">No signals yet — every trade the agent takes is posted here.</div>';
  return rows.map(s => `<div class="jrow"><span class="jt">${esc((s.time || '').slice(5, 19))}</span>
      <span class="je">${esc(s.kind || '')}</span>
      <span style="${s.status === 'posted' ? '' : 'color:var(--danger)'}">${esc(dkSignalLine(s))}</span></div>`).join('');
}

function paintSignals(box) {
  const st = stDesk.stats || {};
  box.innerHTML = `
    <div class="tiny">Every trade the agent takes is posted here the moment MetaTrader answers —
    entry, lots, SL, TP, R:R and the ticket number. Refused orders show in red with the reason.</div>
    <div class="tiny" style="margin:6px 0">${esc(dkAccLine())} · trades ${st.trades_total || 0} · today ${st.trades_today || 0}
      · last hour ${st.trades_hour || 0} · refused ${st.rejected || 0}</div>
    <div id="dk-live">${dkLiveHTML()}</div>
    <h4>Signal terminal</h4>
    <div id="dk-sigs">${dkSignalRows()}</div>
    <div style="margin-top:8px"><button class="btn-secondary btn-sm" onclick="dkClearSignals()">🗑 Clear the terminal</button></div>`;
}

async function dkClearSignals() {
  if (!window.confirm('Clear the signal terminal? The trades stay on your account.')) return;
  await api('/api/desk/signals/clear', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                         body: JSON.stringify({})});
  deskLiveRefresh(); toast('Signal terminal cleared');
}

// ---- MT5 connection panel ---------------------------------------------------
function dkMt5HTML() {
  const m = stDesk.mt5 || {};
  const colour = m.connected ? 'var(--success)' : (m.state === 'no_terminal' ? 'var(--danger)' : 'var(--warning)');
  let h = `<div class="tiny" style="color:${colour}"><b>${esc(m.state || 'unknown')}</b>${m.detail ? ' — ' + esc(m.detail) : ''}</div>`;
  if (m.hint) h += `<div class="tiny">${esc(m.hint)}</div>`;
  if (m.account && m.account.equity != null)
    h += `<div class="tiny">equity ${Number(m.account.equity).toFixed(2)} ${esc(m.account.currency || '')} · balance ${Number(m.account.balance || 0).toFixed(2)}</div>`;
  if (m.terminal) h += `<div class="tiny">terminal: ${esc(m.terminal)}</div>`;
  h += `<div class="tiny">MCP server: ${m.installed ? '✅ installed' : '❌ not installed'} ·
        ${m.registered ? '✅ registered' : '❌ not registered'} ·
        ${m.connected ? '✅ connected' : '❌ not connected'} · package ${esc(m.package || '')}</div>`;
  return h;
}

function paintMT5(box) {
  const m = stDesk.mt5 || {};
  box.innerHTML = `
    <div class="tiny">JMAK installs the MetaTrader 5 MCP server itself, finds MetaTrader 5 for macOS
    (<code>/Applications/MetaTrader 5.app</code>, its Wine bottle and the <code>terminal64.exe</code>
    inside it — given to the server as <code>C:\…</code>) and connects automatically on start-up,
    pre-warming the connection so an order is never delayed.</div>
    <div id="dk-mt5">${dkMt5HTML()}</div>
    <div class="dk-grid">
      ${dkCell('MT5 login', `<input type="text" id="mt-login" value="${esc(m.login || '')}" placeholder="e.g. 5856944">`)}
      ${dkCell('MT5 password', `<input type="password" id="mt-password" value="" placeholder="${m.has_password ? '•••••• (saved)' : 'account password'}">`)}
      ${dkCell('MT5 server', `<input type="text" id="mt-server" value="${esc(m.server || '')}" placeholder="e.g. Deriv-Demo">`)}
      ${dkCell('Terminal path (optional)', `<input type="text" id="mt-path" value="${esc(m.configured_path || '')}" placeholder="auto-detected">`)}
    </div>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:10px">
      <button class="btn-primary btn-sm" onclick="dkSaveMt5()">💾 Save MT5 account</button>
      <button class="btn-primary btn-sm" onclick="dkConnectMt5()">🔍 Detect &amp; Connect MT5</button>
    </div>`;
}

async function dkSaveMt5() {
  const payload = {login: ($('mt-login') || {}).value || '', server: ($('mt-server') || {}).value || '',
                    terminal_path: ($('mt-path') || {}).value || ''};
  const pw = ($('mt-password') || {}).value || '';
  if (pw) payload.password = pw;
  const d = await api('/api/mt5/save', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                         body: JSON.stringify(payload)});
  if (d && d.ok) { toast('💾 MT5 account saved'); deskLiveRefresh(); }
  else toast('Could not save');
}

async function dkConnectMt5() {
  toast('🔍 detecting MetaTrader 5…');
  await api('/api/mt5/connect', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({})});
  setTimeout(deskLiveRefresh, 1500);
  setTimeout(deskLiveRefresh, 5000);
}

// ── Journal ────────────────────────────────────────────────────────────────
async function openJournal(kind) {
  if (kind) jdKind = kind;
  const q = '/api/journal?limit=200' + (jdKind === 'all' ? '' : '&kind=' + encodeURIComponent(jdKind));
  const d = await api(q);
  const entries = d.entries || [];
  const chips = [['all', 'All'], ['runs', 'Runs'], ['steps', 'Steps'],
                 ['notes', 'Notes'], ['strategy', 'Strategy']]
    .map(p => `<button class="chip${jdKind === p[0] ? ' active' : ''}" onclick="openJournal('${p[0]}')">${p[1]}</button>`).join('');
  let rows = entries.map(e => `<div class="jrow">
      <span class="jt">${esc((e.time || '').slice(5, 16))}</span>
      <span class="je">${esc(e.event || '')}</span>
      <span>${esc(e.line || '')}</span></div>`).join('');
  if (!rows) rows = '<div class="tiny">Nothing journaled yet.</div>';
  document.querySelectorAll('[data-journal-modal]').forEach(el => el.remove());
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.setAttribute('data-journal-modal', '1');
  m.innerHTML = `<div class="modal" style="max-width:800px">
    <h3>📓 Journal</h3>
    <p style="font-size:12px">Every strategy step, run outcome and note — recorded automatically.
    The agent can add notes too (journal_note).</p>
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px">${chips}</div>
    <div style="display:flex;gap:6px;margin-bottom:12px">
      <input type="text" id="jd-note" placeholder="Write a note into the journal…" style="flex:1;margin-bottom:0">
      <button class="btn-primary btn-sm" onclick="jdAdd()">＋ Add note</button>
    </div>
    <div id="jd-list">${rows}</div>
    <div class="modal-buttons">
      <button class="btn-secondary btn-sm" onclick="jdClear()">🗑 Clear journal</button>
      <button class="btn-secondary" onclick="closeModal()">Close</button>
    </div></div>`;
  $('modals').appendChild(m);
}
async function jdAdd() {
  const el = $('jd-note');
  const text = ((el && el.value) || '').trim();
  if (!text) { toast('Type a note first'); return; }
  const d = await api('/api/journal/add', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text})});
  if (!d.ok) { toast('✕ ' + (d.error || 'could not add the note')); return; }
  await openJournal();
  toast('📓 Note added');
}
async function jdClear() {
  if (!window.confirm('Clear the whole journal? This cannot be undone.')) return;
  await api('/api/journal/clear', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: '{}'});
  await openJournal();
  toast('Journal cleared');
}

/* ═══════════════════════════════════════════════════════════════════════════
   UPGRADE 3 — TRADERS BOT  (offline signal scanner · scanner + entry ·
                              scanner + AI entry / trade management)
   ═══════════════════════════════════════════════════════════════════════════
   Everything in this mode is OFFLINE: the scanning is done by JMAK's own
   python signal engine (tradersbot.py) — no AI, no API tokens.  Only the
   third sub-mode hands the finished signal to the JMAK agent.               */
let tbData = {settings:{}, modes:[], timeframes:[], signals:[],
              counts:{}, scanner:{}, account:{}, strategies:[], drawings:[], mt5:{},
              script:null, script_build:null, active_strategy:null, has_strategy:false};
let tbBuildJob = null;
let tbTab = 'modes';
let tbTimer = null;
let tbChatLog = [];
let tbChatBusy = false;

function tbOpen(tab) {
  tbTab = tab || tbTab || 'modes';
  openTradersBot(tbTab);
}

async function openTradersBot(tab) {
  if (tab) tbTab = tab;
  document.querySelectorAll('[data-tb-modal]').forEach(el => el.remove());
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.setAttribute('data-tb-modal', '1');
  m.innerHTML = `<div class="modal" style="max-width:960px">
    <h3>🤖 Traders Bot</h3>
    <p style="font-size:12px">Offline signal hunting — <b>no AI, no API tokens</b>. The bot only talks to
      MetaTrader 5: through the MCP server JMAK already uses, or a local MetaTrader 5 connection.
      Nothing here changes your Risk &amp; Target rules — it obeys them.</p>
    <div class="chips" style="margin-bottom:10px">
      <button class="chip" data-tbtab="modes" onclick="tbGo('modes')">🧭 Mode</button>
      <button class="chip" data-tbtab="settings" onclick="tbGo('settings')">🎛 Strategy &amp; scan settings</button>
      <button class="chip" data-tbtab="dash" onclick="tbGo('dash')">📡 Signal dashboard</button>
      <button class="chip" data-tbtab="chat" onclick="tbGo('chat')">💬 Ask JMAK</button>
    </div>
    <div id="tb-body"><div class="tiny">loading…</div></div>
    <div class="modal-buttons">
      <button class="btn-danger" onclick="hardStop()">🛑 Hard stop</button>
      <button class="btn-secondary" onclick="tbClose()">Close</button>
    </div>
  </div>`;
  $('modals').appendChild(m);
  syncBodyLock();
  await tbFetch();
  tbPaint();
  tbStartPoll();
}

function tbClose() {
  tbStopPoll();
  document.querySelectorAll('[data-tb-modal]').forEach(el => el.remove());
  const mods = $('modals');
  if (mods && mods.children.length) { if (mods.lastElementChild) mods.removeChild(mods.lastElementChild); }
}
function tbStartPoll() {
  tbStopPoll();
  tbTimer = setInterval(() => { if (!$('tb-body')) { tbStopPoll(); return; } tbFetch(true); }, 4000);
}
function tbStopPoll() { if (tbTimer) { clearInterval(tbTimer); tbTimer = null; } }

async function tbFetch(soft) {
  const d = await api('/api/tradersbot');
  if (d && !d.error) {
    const keep = tbData.signals;
    Object.assign(tbData, d);
    if (soft) tbPaint(typeof soft === 'boolean' ? undefined : soft, true);
  }
}
function tbGo(tab) { tbTab = tab; tbPaint(); }

function tbSettings() { return tbData.settings || {}; }
function tbMode() { return tbSettings().mode || 'scanner'; }

function tbPaint(only, quiet) {
  const body = $('tb-body'); if (!body) return;
  // a background poll (every 4 s) must NEVER wipe a form the user is typing in:
  // on the tabs that hold input fields it only refreshes the status strip
  if (quiet && (tbTab === 'settings' || tbTab === 'chat')) { tbRefreshStatus(); return; }
  document.querySelectorAll('[data-tbtab]').forEach(b =>
    b.classList.toggle('active', b.getAttribute('data-tbtab') === tbTab));
  const badge = document.querySelector('[data-tbtab="dash"]');
  if (badge) badge.textContent = '📡 Signal dashboard (' + ((tbData.signals || []).length) + ')';
  if (tbTab === 'modes') body.innerHTML = tbModesHTML();
  else if (tbTab === 'settings') body.innerHTML = tbSettingsHTML();
  else if (tbTab === 'dash') body.innerHTML = tbDashHTML();
  else body.innerHTML = tbChatHTML();
}

/* ── status strip ───────────────────────────────────────────────────────── */
function tbStatusHTML() {
  const sc = tbData.scanner || {}, ac = tbData.account || {}, s = tbSettings();
  const prov = sc.provider || 'none';
  const running = !!sc.running;
  const sigs = tbData.signals || [];
  const ready = sigs.filter(x => (x.steps || []).every(st => st.ok)).length;
  const entered = sigs.filter(x => x.status === 'entered').length;
  return `<div class="tb-bar">
    <span class="tb-pill ${prov === 'none' ? 'bad' : 'ok'}">🔌 data: <b>${esc(prov)}</b></span>
    <span class="tb-pill ${running ? 'ok' : ''}">${running ? '▶ auto-scan running' : '■ idle'}</span>
    <span class="tb-pill">scans: <b>${sc.scans || 0}</b></span>
    <span class="tb-pill">signals: <b>${sigs.length}</b></span>
    <span class="tb-pill ${ready ? 'ok' : ''}">fully confirmed: <b>${ready}</b></span>
    <span class="tb-pill ${entered ? 'ok' : ''}">entered: <b>${entered}</b></span>
    <span class="tb-pill">${ac.ok ? ('equity <b>' + Number(ac.equity || 0).toFixed(2) + ' ' + esc(ac.currency || '') + '</b>') : 'account: not connected'}</span>
    ${sc.last_error ? `<span class="tb-pill bad" title="${esc(sc.last_error)}">last error</span>` : ''}
    ${sc.last_scan ? `<span class="tb-pill">last scan ${esc(new Date(sc.last_scan * 1000).toLocaleTimeString())}</span>` : ''}
  </div>`;
}

/* ── TAB 1 — the three modes ────────────────────────────────────────────── */
function tbModesHTML() {
  const s = tbSettings(), cur = tbMode();
  const modes = (tbData.modes || []);
  const cards = modes.map((mo, i) => `<button class="tb-mode ${cur === mo.id ? 'on' : ''}" onclick="tbSetMode('${mo.id}')">
      <span class="tick">${cur === mo.id ? '✓' : ''}</span>
      <div class="n">Mode ${i + 1}</div>
      <div class="t">${esc(mo.label)}</div>
      <div class="d">${esc(mo.help)}</div>
    </button>`).join('');
  let extra = '';
  if (cur === 'scanner') {
    extra = `<div class="dk-run"><b>Offline Signal Scanner</b><br>
      The bot scans your watchlist with your chosen strategy and shows every confirmed signal —
      with the step-by-step confirmation list — on the dashboard. <b>It never places an order.</b>
      <div class="tb-bar" style="margin-top:10px">
        <button class="btn-primary btn-sm" onclick="tbScanNow()">🔍 Scan now</button>
        <button class="btn-secondary btn-sm" onclick="tbAutoScan(${s.auto_scan ? 'false' : 'true'})">
          ${s.auto_scan ? '■ Stop auto-scan' : '▶ Start auto-scan'}</button>
        <button class="btn-secondary btn-sm" onclick="tbGo('dash')">📡 Open the dashboard</button>
      </div></div>`;
  } else if (cur === 'entry') {
    extra = `<div class="dk-run"><b>Offline Scanner + Entry</b><br>
      Same scanner, but a signal where <b>every</b> check passes is executed on MetaTrader 5 with the
      lot size computed from your Risk &amp; Target rules. Refused orders show in red with the reason.
      <div class="tb-bar" style="margin-top:10px">
        <button class="btn-primary btn-sm" onclick="tbScanNow()">🔍 Scan now</button>
        <button class="btn-primary btn-sm" onclick="tbEnterAll()">▶ Enter every ready signal</button>
        <button class="btn-secondary btn-sm" onclick="tbAutoScan(${s.auto_scan ? 'false' : 'true'})">
          ${s.auto_scan ? '■ Stop auto-scan' : '▶ Start auto-scan'}</button>
      </div>
      <label class="check" style="margin-top:8px"><input type="checkbox" id="tb-autoenter" ${s.auto_enter ? 'checked' : ''} onchange="tbSaveAutoEnter(this.checked)">
        <span><b>Auto-execute</b> — place the trade automatically while auto-scan is running
        (only signals where every check passed, and only if the Risk &amp; Target rules allow it)</span></label>
      <div class="tiny">This mode really places orders on your MetaTrader account.</div>
    </div>`;
  } else {
    extra = `<div class="dk-run"><b>Offline Scanner + AI Entry / Trade Management</b><br>
      The offline scanner finds the signal (no tokens spent). The signal is then handed to
      <b>JMAK</b>, who re-checks the market, enters the trade, monitors it and manages it like a
      professional trader. You can talk to JMAK at any time from the <b>Ask JMAK</b> tab —
      about the trade that is open or any trade you have in mind.
      <div class="tb-bar" style="margin-top:10px">
        <button class="btn-primary btn-sm" onclick="tbScanNow()">🔍 Scan now</button>
        <button class="btn-primary btn-sm" onclick="tbSendBestToAI()">🤖 Hand the best signal to JMAK</button>
        <button class="btn-secondary btn-sm" onclick="tbAutoScan(${s.auto_scan ? 'false' : 'true'})">
          ${s.auto_scan ? '■ Stop auto-scan' : '▶ Start auto-scan'}</button>
        <button class="btn-secondary btn-sm" onclick="tbGo('chat')">💬 Talk to JMAK</button>
      </div>
    </div>`;
  }
  const sc = tbData.script || {};
  const scPill = sc.ready
    ? `the scanner script <b>JMAK wrote</b> for <b>${esc(sc.strategy_name || 'your strategy')}</b>
       runs offline (${esc(sc.steps_returned || 0)}/${esc(sc.steps_total || 0)} of your steps) — no AI, no API tokens`
    : `JMAK has <b>not written the scanner script</b> for
       <b>${esc(sc.strategy_name || (tbData.active_strategy || {}).name || 'your strategy')}</b> yet
       ${sc.state === 'stale' ? '— your strategy changed, so it has to be rebuilt' : ''}
       (<a href="#" onclick="tbBuildScript();return false;">ask JMAK to build it now</a>)`;
  return tbStatusHTML() + `<div class="tb-modes">${cards}</div>` + extra +
    `<div class="tiny" style="margin-top:10px">The bot has <b>no built-in rules</b> and no rule
     compiler of its own: ${scPill}.</div>`;
}

async function tbSetMode(mode) {
  const d = await api('/api/tradersbot/settings', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({mode})});
  if (d && d.ok) { tbData.settings = d.settings; toast('Mode: ' + (d.settings.mode === 'scanner' ? 'Offline Signal Scanner'
      : d.settings.mode === 'entry' ? 'Offline Scanner + Entry' : 'Offline Scanner + AI')); tbPaint(); }
  else toast('Could not switch mode');
}
async function tbSaveAutoEnter(on) {
  const d = await api('/api/tradersbot/settings', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({auto_enter: !!on})});
  if (d && d.ok) tbData.settings = d.settings;
}
async function tbAutoScan(on) {
  const d = await api('/api/tradersbot/auto', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({on: !!on})});
  toast(d && d.ok ? (on ? '▶ auto-scan started' : '■ auto-scan stopped') : 'Could not change auto-scan');
  await tbFetch(); tbPaint();
}
async function tbScanNow() {
  toast('🔍 scanning the watchlist…');
  const d = await api('/api/tradersbot/scan', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({})});
  await tbFetch();
  if (d && d.ok) {
    const n = (d.found || []).length;
    toast(n ? ('✅ ' + n + ' signal' + (n > 1 ? 's' : '') + ' found') :
      ('No confirmed setup right now' + ((d.errors || []).length ? ' — ' + d.errors[0] : '')));
    tbTab = 'dash';
  } else {
    toast('Scan failed: ' + ((d && (d.error || (d.errors || [])[0])) || 'unknown error'));
    const st = (d && d.script) || {};
    if (st.state && st.state !== 'ready') tbTab = 'settings';
  }
  tbPaint();
}

/* ── TAB 2 — strategy & scan settings ──────────────────────────────────── */
function tbSettingsHTML() {
  const s = tbSettings();
  // every MetaTrader 5 timeframe — the user picks, nothing is hard-coded
  const tfList = (tbData.timeframes && tbData.timeframes.length ? tbData.timeframes
                  : ['M1','M2','M3','M4','M5','M6','M10','M12','M15','M20','M30',
                     'H1','H2','H3','H4','H6','H8','H12','D1','W1','MN1']);
  const tfLabel = t => {
    const c = (tbData.timeframe_choices || []).find(x => x.id === t);
    return c && c.label ? c.label : t;
  };
  const tfs = tfList.map(t =>
    `<option value="${t}"${s.timeframe === t ? ' selected' : ''}>${tfLabel(t)}</option>`).join('');
  const cfs = ['<option value="">— none —</option>'].concat(tfList.map(t =>
    `<option value="${t}"${s.confirm_timeframe === t ? ' selected' : ''}>${tfLabel(t)}</option>`)).join('');
  const strats = ['<option value="">— none —</option>'].concat((tbData.strategies || []).map(x =>
    `<option value="${esc(x.id)}"${s.strategy_id === x.id ? ' selected' : ''}>${esc(x.name)} (${x.steps} steps)</option>`)).join('');
  return `<div id="tb-status">${tbStatusHTML()}</div>
    <h4>The strategy the bot hunts with</h4>
    <div class="dk-run" style="margin-bottom:8px">
      The Traders Bot has <b>no built-in signal rules</b> and no rule compiler of its own. Every
      check on a signal is a step of <b>your own strategy</b> from the 🎯 Trading section — JMAK
      (the AI) writes a small Python scanner script that hunts exactly those steps, and the bot
      then runs that script offline: no AI, no API tokens, only MetaTrader 5 data.
    </div>
    <div class="dk-grid">
      ${dkCell('Your strategy (Trading section)',
               `<select id="tb-strategy" onchange="tbSaveSettings(true)">${strats}</select>`,
               'Leave as none to run the strategy that is active in the Trading section')}
      ${dkCell('JMAK\'s scanner script',
               `<button class="btn-primary btn-sm" onclick="tbBuildScript()">🤖 Ask JMAK to build the scanner script</button>
                <button class="btn-secondary btn-sm" onclick="tbViewScript()">📄 View the script</button>`,
               'JMAK writes a Python script that hunts your exact steps; the bot then runs that script offline (no AI, no API tokens)')}
      ${dkCell('Chart timeframe (where the signal forms)', `<select id="tb-timeframe">${tfs}</select>`)}
      ${dkCell('Confirmation timeframe (any — higher or lower)', `<select id="tb-confirm_tf">${cfs}</select>`,
               'Your strategy is checked on this timeframe too — higher OR lower than the chart timeframe. ' +
               'The signal only counts as confirmed when your steps agree there as well. Leave it on the none entry to scan the chart timeframe alone.')}
      ${dkCell('Symbols to scan — your watchlist',
               `<input type="text" id="tb-symbols" value="${esc((s.symbols || []).join(', '))}" placeholder="EURUSD, XAUUSD, Volatility 75 Index, Volatility*">
                <button class="btn-secondary btn-sm" style="margin-top:6px" onclick="tbPickSymbols()">📋 Choose pairs from my broker</button>`,
               'Type the symbols separated by commas, spelled exactly as your broker spells them (Volatility 75 Index). A * is a wildcard: Volatility* scans every Volatility index and * scans the whole broker list. Or press 📋 to tick them from your broker\'s own list')}
      ${dkCell('Candles to read per symbol',
               `<input type="number" id="tb-candles" min="60" max="1000" step="10" value="${esc(s.candles)}">`)}
    </div>
    ${tbScriptHTML()}

    <h4>How strict the bot is</h4>
    <div class="dk-grid">
      ${dkCell('Minimum confidence (%)',
               `<input type="number" id="tb-min_confidence" min="0" max="100" step="1" value="${esc(s.min_confidence)}">`,
               'How many of the checks must agree before a signal is shown')}
      ${dkCell('Minimum reward : risk',
               `<input type="number" id="tb-min_rr" min="0" max="20" step="0.1" value="${esc(s.min_rr)}">`,
               'A signal is dropped if the profit is not at least this many times the risk')}
      ${dkCell('Seconds between auto-scans',
               `<input type="number" id="tb-scan_interval_seconds" min="5" max="3600" step="5" value="${esc(s.scan_interval_seconds)}">`)}
      ${dkCell('Signals kept on the dashboard',
               `<input type="number" id="tb-max_signals" min="5" max="300" step="5" value="${esc(s.max_signals)}">`)}
      ${dkCell('Bars drawn on the chart',
               `<input type="number" id="tb-chart_bars" min="30" max="300" step="10" value="${esc(s.chart_bars)}">`)}
    </div>
    <label class="check"><input type="checkbox" id="tb-use_risk_rules"${s.use_risk_rules ? ' checked' : ''}>
      <span>Use the <b>Risk &amp; Target</b> numbers from the Trading section for the stop loss and
      the take profit (recommended — this is what the desk enforces)</span></label>
    <label class="check"><input type="checkbox" id="tb-auto_scan"${s.auto_scan ? ' checked' : ''}>
      <span>Scan automatically in the background</span></label>
    <div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap">
      <button class="btn-primary btn-sm" onclick="tbSaveSettings()">💾 Save the Traders Bot settings</button>
      <button class="btn-secondary btn-sm" onclick="tbScanNow()">🔍 Scan now</button>
    </div>`;
}
/* ── the scanner script JMAK wrote for the user's strategy ──────────────── */
function tbScriptHTML() {
  const c = tbData.script, b = tbData.script_build || {};
  const running = !!(b.running) || !!tbBuildJob;
  const btn = `<button class="btn-primary btn-sm" onclick="tbBuildScript()"${running ? ' disabled' : ''}>
      ${running ? '🤖 JMAK is writing the scanner script…' : '🤖 Ask JMAK to build the scanner script'}</button>`;
  if (!c || c.state === 'no-strategy') {
    return `<div class="dk-run" id="tb-script" style="margin-top:10px">
      <b>No strategy yet.</b> Save a strategy in the 🎯 Trading section (one condition per step,
      e.g. <i>EMA20 is above EMA50</i>) — the Traders Bot has no rules of its own, so there is
      nothing for JMAK to build a scanner for.</div>`;
  }
  const head = `<div id="tb-script" class="dk-run" style="margin-top:10px">
    <b>“${esc(c.strategy_name || 'your strategy')}”</b> — `;
  const steps = (c.steps || []).map((t, i) => `<div class="sig-step ${c.ready ? 'ok' : 'warn'}">
      <span class="m">${i + 1}</span><span>${esc(t)}</span></div>`).join('');
  if (c.state === 'ready') {
    return head + `<b>JMAK's scanner script is ready</b>
      <span class="tiny">(written ${esc(c.built_at || '')}${c.agent ? ' by ' + esc(c.agent) : ''} ·
      ${esc(c.size || 0)} bytes · step ${esc(c.steps_returned || 0)}/${esc(c.steps_total || 0)} returned on the test candles)</span>
      <div class="sig-steps" style="margin-top:6px">${steps}</div>
      <div class="tiny" style="margin-top:6px">${esc(c.message || '')}</div>
      <div class="tb-bar" style="margin-top:8px">${btn}
        <button class="btn-secondary btn-sm" onclick="tbViewScript()">📄 View the script</button>
        <button class="btn-secondary btn-sm" onclick="tbDeleteScript()">🗑 Forget it</button></div>
      ${(c.warnings || []).length ? `<div class="tiny" style="color:var(--warn)">⚠ ${esc(c.warnings.join(' · '))}</div>` : ''}
    </div>`;
  }
  const why = c.state === 'stale'
    ? 'Your strategy changed after JMAK wrote the script, so the bot will not use it.'
    : (c.state === 'failed'
        ? "JMAK's last attempt was rejected:"
        : 'JMAK has not written the scanner script for this strategy yet.');
  return head + `<b>${c.state === 'stale' ? 'The scanner script is out of date' : (c.state === 'failed' ? 'The scanner script was rejected' : 'No scanner script yet')}</b>
    <div class="tiny">${esc(why)}</div>
    ${(c.errors || []).length ? `<ul class="tiny" style="color:var(--bad);margin:6px 0 0 16px">${
        c.errors.map(e => `<li>${esc(e)}</li>`).join('')}</ul>` : ''}
    <div class="sig-steps" style="margin-top:6px">${steps}</div>
    <div class="tb-bar" style="margin-top:8px">${btn}
      <button class="btn-secondary btn-sm" onclick="tbViewScript()">📄 View the script</button></div>
    ${b.error ? `<div class="tiny" style="color:var(--bad)">last try: ${esc(b.error)}</div>` : ''}
  </div>`;
}
async function tbBuildScript() {
  if (tbBuildJob) { toast('🤖 JMAK is already writing the scanner script…'); return; }
  const sid = (tbData.settings || {}).strategy_id || (tbData.script || {}).strategy_id || '';
  toast('🤖 asking JMAK to write the scanner script for your strategy…');
  const d = await api('/api/tradersbot/build', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: sid})});
  if (!d || !d.ok) { toast('✕ ' + ((d && d.error) || 'could not reach JMAK')); return; }
  if (!d.job) { toast(d.message || 'JMAK is already writing a script'); await tbFetch(); tbPaint(); return; }
  tbBuildJob = d.job;
  tbPaint();
  const j = await tbWaitJob(d.job);
  tbBuildJob = null;
  await tbFetch();
  const st = (tbData.script || {}).state;
  if (j.state === 'done') toast('✅ JMAK wrote the scanner script — the bot runs your strategy offline now');
  else if (j.state === 'stopped') toast('🛑 Stopped by the Hard Stop');
  else toast('✕ ' + ((j.reply || j.error || 'JMAK could not write the script').slice(0, 180)));
  tbPaint();
}
async function tbViewScript() {
  const sid = (tbData.settings || {}).strategy_id || (tbData.script || {}).strategy_id || '';
  const d = await api('/api/tradersbot/script?id=' + encodeURIComponent(sid));
  if (!d || !d.ok) { toast('✕ could not load the script'); return; }
  const c = d.script || {};
  const src = d.source || '';
  document.querySelectorAll('[data-script-modal]').forEach(el => el.remove());
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.setAttribute('data-script-modal', '1');
  m.innerHTML = `<div class="modal" style="max-width:1000px">
    <h3>📄 The scanner script JMAK wrote</h3>
    <p style="font-size:12px">This is the file the Traders Bot runs on every scan —
      <b>${esc(c.strategy_name || 'your strategy')}</b>${c.built_at ? ' · built ' + esc(c.built_at) : ''}.
      It is plain Python, offline: no AI, no API tokens. Click outside this box (or press Esc) to close.</p>
    ${src ? `<pre class="tb-code" style="max-height:52vh;overflow:auto;white-space:pre;font-size:11px;padding:10px;border-radius:8px">${esc(src)}</pre>`
          : `<div class="dk-run">JMAK has not written a scanner script for this strategy yet.</div>`}
    <div class="modal-buttons">
      <button class="btn-secondary" onclick="closeModal()">Close</button>
    </div></div>`;
  $('modals').appendChild(m);
  syncBodyLock();
}
async function tbDeleteScript() {
  if (!window.confirm('Forget the scanner script JMAK wrote for this strategy? The bot will not scan until JMAK writes a new one.')) return;
  const sid = (tbData.settings || {}).strategy_id || (tbData.script || {}).strategy_id || '';
  const d = await api('/api/tradersbot/script/delete', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id: sid})});
  if (d && d.ok) { toast('🗑 Scanner script removed'); await tbFetch(); tbPaint(); }
  else toast('✕ could not remove it');
}
async function tbSaveSettings(quiet) {
  const payload = {
    strategy_id: ($('tb-strategy') || {}).value || '',
    timeframe: ($('tb-timeframe') || {}).value, confirm_timeframe: ($('tb-confirm_tf') || {}).value || '',
    symbols: (($('tb-symbols') || {}).value || ''),
    candles: dkNum('tb-candles'), min_confidence: dkNum('tb-min_confidence'), min_rr: dkNum('tb-min_rr'),
    scan_interval_seconds: dkNum('tb-scan_interval_seconds'), max_signals: dkNum('tb-max_signals'),
    chart_bars: dkNum('tb-chart_bars'), use_risk_rules: dkChk('tb-use_risk_rules'),
    auto_scan: dkChk('tb-auto_scan')
  };
  const sel = (tbData.strategies || []).find(x => x.id === payload.strategy_id);
  payload.strategy_name = sel ? sel.name : '';
  const d = await api('/api/tradersbot/settings', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
  if (d && d.ok) {
    tbData.settings = d.settings;
    await tbFetch();                                  // refresh the scanner-script status
    toast('💾 Traders Bot settings saved');
    const sc = tbData.script || {};
    if (sc.state === 'missing' || sc.state === 'stale') tbBuildScript();   // JMAK writes it now
    tbPaint();
  } else toast('Could not save the Traders Bot settings');
}

/* refresh ONLY the status strip (used by the background poll) */
function tbRefreshStatus() {
  const el = $('tb-status'); if (el) el.innerHTML = tbStatusHTML();
}

/* ── choosing the pairs to scan (symbols) ──────────────────────────────── */
let tbSymAll = [];          // the broker's instrument list
let tbSymSel = null;        // Set — the ones that are ticked
async function tbPickSymbols() {
  const cur = (($('tb-symbols') || {}).value || '');
  // the spelling is kept exactly as it is in the box — never upper-cased
  tbSymSel = new Set(cur.split(',').map(x => x.trim()).filter(Boolean));
  tbSymAll = [];
  document.querySelectorAll('[data-sym-modal]').forEach(el => el.remove());
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.setAttribute('data-sym-modal', '1');
  m.innerHTML = `<div class="modal" style="max-width:680px">
    <h3>📋 Choose the pairs to scan</h3>
    <p style="font-size:12px">These are the instruments your MetaTrader 5 broker offers — read
      straight from MetaTrader 5 (offline, no internet). Tick the ones the Traders Bot should
      watch, then press <b>Use the ticked pairs</b>.</p>
    <input type="text" id="sym-search" placeholder="Search — e.g. XAU, USD, Volatility…"
           oninput="tbSymRender()" autocomplete="off">
    <div class="tiny" id="sym-count"></div>
    <div class="tiny" id="sym-msg" style="color:var(--warn)"></div>
    <div class="sym-list" id="sym-list"><div class="tiny">loading your broker's instruments…</div></div>
    <div class="modal-buttons">
      <button class="btn-primary" onclick="tbSymApply()">✔ Use the ticked pairs</button>
      <button class="btn-secondary" onclick="tbSymClose()">Cancel</button>
    </div></div>`;
  $('modals').appendChild(m);
  syncBodyLock();
  const d = await api('/api/tradersbot/symbols');
  tbSymAll = (d && d.ok && (d.symbols || []).length) ? d.symbols : [];
  tbSymSource = (d && d.ok) ? (d.source || '') : '';
  // MetaTrader looks a symbol up by its exact name ("Volatility 75 Index"), so
  // match what the user typed against the broker list ignoring case only —
  // the broker's own spelling is what gets ticked and saved.
  if (tbSymAll.length && tbSymSel.size) {
    const byUp = {};
    tbSymAll.forEach(x => { byUp[String(x).toUpperCase()] = x; });
    const fixed = new Set();
    tbSymSel.forEach(x => fixed.add(byUp[String(x).toUpperCase()] || x));
    tbSymSel = fixed;
  }
  if (!tbSymAll.length) {
    // MetaTrader 5 is not reachable — still let the user tick / untick what they already have
    tbSymAll = Array.from(tbSymSel);
    const msg = $('sym-msg');
    if (msg) msg.textContent = 'MetaTrader 5 is not connected right now, so the broker\'s full ' +
      'instrument list could not be read' + (d && d.error ? ' (' + d.error + ')' : '') + '. ' +
      'Your current pairs are listed below — tick / untick them, or type the symbols straight ' +
      'into the box and press Save.';
    tbSymRender();
    return;
  }
  const msg0 = $('sym-msg'); if (msg0) msg0.textContent = '';
  tbSymRender();
}
let tbSymSource = '';
function tbSymRender() {
  const list = $('sym-list'); if (!list) return;
  const q = ((($('sym-search') || {}).value || '')).trim().toUpperCase();
  const rows = tbSymAll.filter(x => !q || String(x).toUpperCase().indexOf(q) >= 0);
  const c = $('sym-count');
  if (c) c.textContent = rows.length + ' of ' + tbSymAll.length + ' instrument(s) · ' +
    tbSymSel.size + ' ticked' + (tbSymSource ? ' · from ' + tbSymSource : '');
  if (!tbSymAll.length) {
    list.innerHTML = `<div class="tiny" style="padding:8px">No pairs saved yet — close this box
      and type the symbols into the <b>Symbols to scan</b> box (e.g. <i>EURUSD, XAUUSD</i>).</div>`;
    return;
  }
  if (!rows.length) { list.innerHTML = `<div class="tiny" style="padding:8px">No instrument matches “${esc(q)}”.</div>`; return; }
  list.innerHTML = rows.map(x => `<label class="sym-row"><input type="checkbox" data-sym="${esc(x)}"${tbSymSel.has(x) ? ' checked' : ''} onchange="tbSymToggle(this)"><span>${esc(x)}</span></label>`).join('');
}
function tbSymToggle(el) {
  const x = el.getAttribute('data-sym');
  if (el.checked) tbSymSel.add(x); else tbSymSel.delete(x);
  const c = $('sym-count');
  if (c) c.textContent = tbSymAll.length + ' instrument(s) · ' + tbSymSel.size + ' ticked' +
    (tbSymSource ? ' · from ' + tbSymSource : '');
}
function tbSymApply() {
  const picks = Array.from(tbSymSel || []).filter(Boolean);
  const inp = $('tb-symbols');
  if (inp) inp.value = picks.join(', ');
  tbSymClose();
  toast('✅ ' + picks.length + ' pair(s) selected — press 💾 Save the Traders Bot settings');
}
function tbSymClose() {
  document.querySelectorAll('[data-sym-modal]').forEach(el => el.remove());
  syncBodyLock();
}

/* ── TAB 3 — the signal dashboard ──────────────────────────────────────── */
function tbDashHTML() {
  const sigs = (tbData.signals || []).slice().reverse();
  const s = tbSettings();
  let h = '<div id="tb-status">' + tbStatusHTML() + '</div>';
  h += `<div class="tb-bar">
      <button class="btn-primary btn-sm" onclick="tbScanNow()">🔍 Scan now</button>
      ${s.mode === 'entry' ? '<button class="btn-primary btn-sm" onclick="tbEnterAll()">▶ Enter every ready signal</button>' : ''}
      ${s.mode === 'ai' ? '<button class="btn-primary btn-sm" onclick="tbSendBestToAI()">🤖 Hand the best signal to JMAK</button>' : ''}
      <button class="btn-secondary btn-sm" onclick="tbAutoScan(${s.auto_scan ? 'false' : 'true'})">
        ${s.auto_scan ? '■ Stop auto-scan' : '▶ Start auto-scan'}</button>
      <button class="btn-secondary btn-sm" onclick="tbClearSignals()">🗑 Clear the dashboard</button>
      <button class="btn-danger btn-sm" onclick="hardStop()">🛑 Hard stop</button>
    </div>`;
  const scr = tbData.script || {};
  h += `<div class="tiny" style="margin-bottom:8px">
      Mode: <b>${esc((tbData.modes.find(m => m.id === s.mode) || {}).label || s.mode)}</b> ·
      your strategy: <b>${esc((tbData.active_strategy || {}).name || '(none)')}</b>
      (${scr.ready
          ? `scanner script written by JMAK ${esc(scr.built_at || '')} · ${esc(scr.steps_returned || 0)}/${esc(scr.steps_total || 0)} steps`
          : `<span style="color:var(--warn)">no scanner script yet — ask JMAK to build it</span>`}) ·
      watchlist: <b>${esc((s.symbols || []).join(', ') || '—')}</b></div>`;
  if (!sigs.length) {
    h += `<div class="dk-run">No signals on the dashboard yet. Save your strategy in the
      <b>🎯 Trading section</b>, pick it in <b>Strategy &amp; scan settings</b>, let
      <b>JMAK write the scanner script</b> for it (🤖 Ask JMAK to build the scanner script), then
      press <b>🔍 Scan now</b>. The bot only hunts the rules <b>you</b> wrote — it has none of its own.</div>`;
  } else {
    h += sigs.map(tbSignalCard).join('');
  }
  h += tbDrawingsHTML();
  return h;
}

function tbSignalCard(s) {
  const side = String(s.side || '').toUpperCase();
  const cls = side === 'BUY' ? 'buy' : 'sell';
  const steps = (s.steps || []).map(st => `<div class="sig-step ${st.ok ? 'ok' : 'no'}">
      <span class="m">${st.ok ? '✔' : '✘'}</span>
      <span><b>${esc(st.name)}</b>${st.detail ? ` <span class="d">— ${esc(st.detail)}</span>` : ''}</span>
    </div>`).join('');
  const passed = (s.steps || []).filter(x => x.ok).length;
  const total = (s.steps || []).length;
  const ready = total > 0 && passed === total;
  const st = String(s.status || 'watching');
  const stColour = st === 'entered' ? 'ok' : (st === 'refused' || st === 'stopped' ? 'bad' : (ready ? 'ok' : 'warn'));
  const mode = tbMode();
  const f = (v) => (v == null || v === '' ? '—' : Number(v).toFixed(5));
  return `<div class="sig-card ${cls} ${st === 'entered' ? 'entered' : ''}">
    <div class="sig-head">
      <span class="sig-sym">${esc(s.symbol)}</span>
      <span class="sig-side ${cls}">${esc(side)}</span>
      <span class="sig-tag">${esc(s.timeframe)}${s.confirm_timeframe ? ' · ' + esc(s.confirm_timeframe) : ''}</span>
      <span class="tb-pill ${stColour}" style="margin-left:auto">${ready ? '✅ fully confirmed' : '⏳ ' + passed + '/' + total + ' confirmed'}${st !== 'watching' ? ' · ' + esc(st) : ''}</span>
    </div>
    <div class="sig-tag">your strategy: <b>${esc(s.strategy || '(unnamed)')}</b>${
      s.rules_total ? ` (${esc(s.rules_compiled)}/${esc(s.rules_total)} steps in JMAK's scanner script)` : ''
    } · ${esc(s.created || '')}${s.ticket ? ' · ticket ' + esc(s.ticket) : ''}</div>
    <div class="sig-grid">
      <div class="sig-kv"><b>Entry</b><span>${f(s.entry)}</span></div>
      <div class="sig-kv"><b>Stop loss</b><span>${f(s.sl)}</span></div>
      <div class="sig-kv"><b>Take profit</b><span>${f(s.tp)}</span></div>
      <div class="sig-kv"><b>Reward : risk</b><span>${s.rr == null ? '—' : Number(s.rr).toFixed(2)}</span></div>
      <div class="sig-kv"><b>Confidence</b><span>${s.confidence || 0}%</span></div>
      <div class="sig-kv"><b>Price now</b><span>${f(s.price)}</span></div>
    </div>
    <div class="tb-progress"><i style="width:${total ? Math.round(passed / total * 100) : 0}%"></i></div>
    <div class="sig-steps">${steps}</div>
    ${s.entry_note ? `<div class="tiny" style="margin-top:4px">${esc(s.entry_note)}</div>` : ''}
    <div class="sig-actions">
      <button class="btn-secondary btn-sm" onclick="tbShowChart('${esc(s.id)}')">📈 View chart</button>
      <button class="btn-secondary btn-sm" onclick="tbDrawDialog('${esc(s.symbol)}', ${Number(s.entry) || 0})">✏ Add drawing</button>
      ${mode !== 'scanner' && st !== 'entered'
        ? `<button class="btn-primary btn-sm" onclick="tbEnter('${esc(s.id)}')">▶ Enter this trade</button>` : ''}
      ${mode === 'ai'
        ? `<button class="btn-primary btn-sm" onclick="tbSendToAI('${esc(s.id)}')">🤖 Hand to JMAK</button>` : ''}
      <button class="btn-secondary btn-sm" onclick="tbDeleteSignal('${esc(s.id)}')">🗑</button>
    </div>
  </div>`;
}

function tbDrawingsHTML() {
  const ds = tbData.drawings || [];
  if (!ds.length) return '';
  return `<h4>Your drawings — they are drawn on every chart</h4>
    <div class="tiny">Add a horizontal level, a zone or a trend line, and it shows up on the
    signal chart for that symbol.</div>` +
    ds.map(d => `<div class="jrow"><span class="je">${esc(d.kind)}</span>
      <span>${esc(d.symbol)} · ${Number(d.price).toFixed(5)}${d.kind !== 'hline' ? ' → ' + Number(d.price2).toFixed(5) : ''}</span>
      <span class="tiny">${esc(d.label || '')}</span>
      <button class="mini" onclick="tbDelDrawing('${esc(d.id)}')">✕</button></div>`).join('');
}

/* ── signal chart image (UPGRADE 4) ─────────────────────────────────────── */
function tbShowChart(id) {
  document.querySelectorAll('[data-chart-modal]').forEach(el => el.remove());
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.setAttribute('data-chart-modal', '1');
  m.innerHTML = `<div class="modal" style="max-width:1080px">
    <h3>📈 Signal chart</h3>
    <p style="font-size:12px">The entry chart for this signal — candles, the entry / stop / target
      lines, the Fair Value Gap the scanner found, the swing points it used, and your own drawings.
      Click outside this box (or press Esc) to close it.</p>
    <img class="tb-chart" id="tb-chart-img" alt="signal chart"
         src="/api/tradersbot/chart?id=${encodeURIComponent(id)}&theme=${theme}&t=${Date.now()}"
         onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'dk-run',textContent:'The chart could not be drawn — the signal has no candles stored. Run a scan while MetaTrader 5 is connected.'}))">
    <div class="tiny" style="margin-top:8px">Rendered by JMAK's own offline chart engine — no internet needed.</div>
    <div class="modal-buttons">
      <button class="btn-secondary" onclick="tbShowChart('${esc(id)}')">🔄 Redraw</button>
      <button class="btn-secondary" onclick="closeModal()">Close</button>
    </div></div>`;
  $('modals').appendChild(m);
  syncBodyLock();
}

function tbDrawDialog(symbol, price) {
  document.querySelectorAll('[data-draw-modal]').forEach(el => el.remove());
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.setAttribute('data-draw-modal', '1');
  m.innerHTML = `<div class="modal" style="max-width:470px">
    <h3>✏ Add a drawing — ${esc(symbol)}</h3>
    <p style="font-size:12px">Your drawing is saved for <b>${esc(symbol)}</b> and drawn on every
      chart of that symbol from now on.</p>
    <label>What kind of drawing?</label>
    <select id="dr-kind">
      <option value="hline">Horizontal level (one price)</option>
      <option value="zone">Zone / box (two prices)</option>
      <option value="trendline">Trend line (two prices)</option>
    </select>
    <label>Price</label>
    <input type="number" id="dr-price" step="any" value="${price ? Number(price).toFixed(5) : ''}" placeholder="e.g. 1.10250">
    <label>Second price (zones and trend lines only)</label>
    <input type="number" id="dr-price2" step="any" placeholder="e.g. 1.10500">
    <label>Label (optional)</label>
    <input type="text" id="dr-label" placeholder="e.g. my supply zone">
    <label>Colour</label>
    <select id="dr-color">
      <option value="#f0a020">Amber</option><option value="#38bdf8">Blue</option>
      <option value="#ef4444">Red</option><option value="#10a37f">Green</option>
      <option value="#8b7cf6">Purple</option>
    </select>
    <div class="modal-buttons">
      <button class="btn-secondary" onclick="closeModal()">Cancel</button>
      <button class="btn-primary" onclick="tbSaveDrawing('${esc(symbol)}')">💾 Save drawing</button>
    </div></div>`;
  $('modals').appendChild(m);
  syncBodyLock();
}
async function tbSaveDrawing(symbol) {
  const payload = {symbol, kind: ($('dr-kind') || {}).value,
    price: dkNum('dr-price'), price2: dkNum('dr-price2'),
    label: ($('dr-label') || {}).value || '', color: ($('dr-color') || {}).value};
  if (!payload.price) { toast('Type a price first'); return; }
  const d = await api('/api/tradersbot/drawings/add', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
  if (d && d.ok) { closeModal(); await tbFetch(); tbPaint(); toast('✏ Drawing saved'); }
  else toast('Could not save the drawing');
}
async function tbDelDrawing(id) {
  const d = await api('/api/tradersbot/drawings/delete', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id})});
  if (d && d.ok) { await tbFetch(); tbPaint(); }
}

/* ── actions ────────────────────────────────────────────────────────────── */
async function tbEnter(id) {
  if (!window.confirm('Place this trade on your MetaTrader account now?\n\nThe lot size and the ' +
      'stop loss / take profit come from your Risk & Target rules.')) return;
  toast('▶ sending the order…');
  const d = await api('/api/tradersbot/enter', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id})});
  await tbFetch();
  if (d && d.ok) toast('✅ Order accepted' + (d.ticket ? ' — ticket ' + d.ticket : '') + (d.note ? ' · ' + d.note : ''));
  else toast('✕ ' + ((d && d.error) || 'the order was refused'));
  tbPaint();
}
async function tbEnterAll() {
  if (!window.confirm('Place EVERY fully-confirmed signal on your MetaTrader account?')) return;
  const d = await api('/api/tradersbot/enter_all', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({})});
  await tbFetch();
  const done = (d && d.done) || [], failed = (d && d.failed) || [];
  toast(done.length ? ('✅ ' + done.length + ' trade(s) opened' + (failed.length ? ' · ' + failed.length + ' refused' : ''))
                    : ('Nothing was opened' + (failed.length ? ' — ' + failed[0].error : '')));
  tbPaint();
}
async function tbWaitJob(jid) {
  const t0 = Date.now();
  while (Date.now() - t0 < 900000) {
    await new Promise(r => setTimeout(r, 1500));
    const j = await api('/api/tradersbot/job?id=' + encodeURIComponent(jid));
    if (!j || j.state === 'missing') return {state: 'error', error: 'the job disappeared'};
    if (j.state !== 'running') return j;
  }
  return {state: 'error', error: 'timed out waiting for JMAK'};
}

async function tbSendToAI(id) {
  toast('🤖 handing the signal to JMAK…');
  const d = await api('/api/tradersbot/ai', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id})});
  if (!d || !d.ok) { toast('✕ ' + ((d && d.error) || 'could not start JMAK')); return; }
  tbTab = 'chat';
  tbChatLog.push({who: 'a', text: 'JMAK is reviewing the signal and the live market…'});
  tbPaint();
  const j = await tbWaitJob(d.job);
  if (j.state === 'done' && j.reply) tbChatLog.push({who: 'a', text: j.reply});
  else if (j.state === 'stopped') tbChatLog.push({who: 'e', text: 'Stopped by the Hard Stop.'});
  else if (j.state === 'error') tbChatLog.push({who: 'e', text: j.error || 'JMAK could not answer.'});
  else tbChatLog.push({who: 'e', text: 'JMAK finished without a reply.'});
  await tbFetch(); tbPaint();
  const log = $('tb-chatlog'); if (log) log.scrollTop = log.scrollHeight;
}
async function tbSendBestToAI() {
  const sigs = (tbData.signals || []).filter(x => x.status === 'watching');
  if (!sigs.length) { toast('Scan first — there is no signal to hand over'); return; }
  sigs.sort((a, b) => ((b.steps || []).filter(s => s.ok).length - (a.steps || []).filter(s => s.ok).length) ||
                      ((b.confidence || 0) - (a.confidence || 0)));
  tbSendToAI(sigs[0].id);
}
async function tbDeleteSignal(id) {
  const d = await api('/api/tradersbot/signal/delete', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({id})});
  if (d && d.ok) { await tbFetch(); tbPaint(); }
}
async function tbClearSignals() {
  if (!window.confirm('Clear the signal dashboard? This does not touch your trades.')) return;
  await api('/api/tradersbot/signals/clear', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: '{}'});
  await tbFetch(); tbPaint(); toast('Dashboard cleared');
}

/* ── TAB 4 — talk to JMAK (mode 3) ─────────────────────────────────────── */
function tbChatHTML() {
  const s = tbSettings();
  const log = tbChatLog.length ? tbChatLog.map(c => `<div class="${c.who === 'u' ? 'u' : (c.who === 'e' ? 'e' : 'a')}">
      <b>${c.who === 'u' ? 'You' : (c.who === 'e' ? 'Error' : 'JMAK')}:</b> ${esc(c.text)}</div>`).join('')
    : `<div class="tiny">Talk to JMAK about any trade — the one it is managing, one it is watching,
       or one you are thinking about. Try:<br>
       · “what is happening on EURUSD right now?”<br>
       · “take the trade on the XAUUSD signal and manage it”<br>
       · “move the stop loss of my open trade to break-even”<br>
       · “close my open trade — the reason for it is gone”</div>`;
  return '<div id="tb-status">' + tbStatusHTML() + '</div>' + `
    <div class="dk-run" style="margin-bottom:10px">
      <b>💬 Ask JMAK</b> — ${s.mode === 'ai'
        ? 'Mode 3 is active: JMAK will scan, enter and manage the trades, and answer you here.'
        : 'You are in <b>' + esc((tbData.modes.find(m => m.id === s.mode) || {}).label || s.mode) +
          '</b>. JMAK still answers here — switch to Mode 3 for full AI trade management.'}
    </div>
    <div class="tb-chatlog" id="tb-chatlog">${log}</div>
    <div style="display:flex;gap:8px">
      <input type="text" id="tb-chat-input" placeholder="Tell JMAK what to do, or ask about a trade…"
             style="flex:1;margin-bottom:0" onkeydown="if(event.key==='Enter'){tbChatSend();}">
      <button class="btn-primary" id="tb-chat-send" onclick="tbChatSend()">Send</button>
    </div>
    <div class="tiny" style="margin-top:8px">This is the AI part — it uses your normal model and tokens.</div>`;
}
async function tbChatSend() {
  const el = $('tb-chat-input'); if (!el) return;
  const text = (el.value || '').trim();
  if (!text || tbChatBusy) return;
  el.value = '';
  tbChatLog.push({who: 'u', text});
  tbChatBusy = true;
  const send = $('tb-chat-send'); if (send) { send.disabled = true; send.textContent = '…'; }
  tbPaint();
  const d = await api('/api/tradersbot/chat', {method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text})});
  if (!d || !d.ok) {
    tbChatBusy = false;
    tbChatLog.push({who: 'e', text: (d && d.error) || 'JMAK could not answer.'});
  } else {
    tbChatLog.push({who: 'a', text: 'JMAK is thinking…'});
    tbPaint();
    const log0 = $('tb-chatlog'); if (log0) log0.scrollTop = log0.scrollHeight;
    const j = await tbWaitJob(d.job);
    tbChatLog.pop();
    tbChatBusy = false;
    if (j.state === 'done' && j.reply) tbChatLog.push({who: 'a', text: j.reply});
    else if (j.state === 'stopped') tbChatLog.push({who: 'e', text: 'Stopped by the Hard Stop.'});
    else if (j.state === 'error') tbChatLog.push({who: 'e', text: j.error || 'JMAK could not answer.'});
    else tbChatLog.push({who: 'a', text: 'JMAK finished without a reply.'});
  }
  await tbFetch(); tbPaint();
  const log = $('tb-chatlog'); if (log) log.scrollTop = log.scrollHeight;
}

/* ═══════════════════════════════════════════════════════════════════════════
   UPGRADE 7 — USER PROFILES  (create · switch · backup · restore)
   ═══════════════════════════════════════════════════════════════════════════ */
let pfData = {profiles: [], backups: [], active: '', current: {}};

async function openProfiles() {
  document.querySelectorAll('[data-pf-modal]').forEach(el => el.remove());
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.setAttribute('data-pf-modal', '1');
  m.innerHTML = `<div class="modal" style="max-width:780px"><div id="pf-body"><div class="tiny">loading…</div></div></div>`;
  $('modals').appendChild(m);
  syncBodyLock();
  await pfFetch();
}
async function pfFetch() {
  const d = await api('/api/profiles');
  if (d && !d.error) pfData = d;
  const body = $('pf-body'); if (body) body.innerHTML = pfHTML();
}
function pfHTML() {
  const cur = pfData.current || {};
  const rows = (pfData.profiles || []).map(p => `<div class="pf-row ${p.active ? 'on' : ''}">
      <div class="pf-av">${esc((p.name || '?').slice(0, 1).toUpperCase())}</div>
      <div style="flex:1;min-width:0">
        <div class="pf-name">${esc(p.name)} ${p.active ? '<span class="tb-pill ok">active</span>' : ''}</div>
        <div class="pf-meta">${esc(p.note || '')}${p.note ? ' · ' : ''}${p.size_human || ''} · created ${esc((p.created || '').slice(0, 10))}</div>
      </div>
      ${p.active ? '' : `<button class="btn-primary btn-sm" onclick="pfActivate('${esc(p.id)}')">Use</button>`}
      <button class="btn-secondary btn-sm" onclick="pfRename('${esc(p.id)}','${esc(p.name)}')">Rename</button>
      <button class="btn-secondary btn-sm" onclick="pfBackup('${esc(p.id)}')">💾 Backup</button>
      ${p.active ? '' : `<button class="btn-danger btn-sm" onclick="pfDelete('${esc(p.id)}','${esc(p.name)}')">🗑</button>`}
    </div>`).join('');
  const bks = (pfData.backups || []).map(b => `<div class="pf-row">
      <div class="pf-av" style="background:var(--ok-bg);color:var(--ok-fg)">🗄</div>
      <div style="flex:1;min-width:0">
        <div class="pf-name">${esc(b.name)}</div>
        <div class="pf-meta">${esc(b.profile || '')} · ${esc(b.size_human)} · ${b.files} file(s) · ${esc(b.modified)}</div>
      </div>
      <button class="btn-primary btn-sm" onclick="pfRestore('${esc(b.name)}')">⤴ Restore into “${esc(cur.name || '')}”</button>
      <button class="btn-secondary btn-sm" onclick="pfRestoreNew('${esc(b.name)}')">Restore as new</button>
      <button class="btn-danger btn-sm" onclick="pfDelBackup('${esc(b.name)}')">🗑</button>
    </div>`).join('');
  return `<h3>👤 User profiles</h3>
    <p style="font-size:12px">Each profile is a complete JMAK user — settings, API keys, chats, strategies,
      the Trading section, the Traders Bot dashboard, plugins and attachments.
      Backups are zip files you can keep or move to another Mac.</p>
    <div class="dk-run" style="margin-bottom:12px">
      You are using <b>${esc(cur.name || '')}</b>${cur.note ? ' — ' + esc(cur.note) : ''}.
      Data folder: <code>${esc(pfData.home || '')}</code>
    </div>
    <h4>Profiles</h4>
    ${rows || '<div class="tiny">No profiles yet.</div>'}
    <h4>Create a new profile</h4>
    <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-start">
      <input type="text" id="pf-new-name" placeholder="Profile name — e.g. Ada" style="flex:1;min-width:150px;margin-bottom:0">
      <button class="btn-primary" onclick="pfCreate()">＋ Create</button>
    </div>
    <label class="check" style="margin-top:8px"><input type="checkbox" id="pf-new-clone">
      <span>Copy my current data into the new profile (otherwise it starts empty)</span></label>
    <div class="tiny">Switching profiles saves the profile you leave and loads the one you pick.
      The open chat keeps working — reload the window if a setting looks stale.</div>
    <h4>Backups</h4>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px">
      <button class="btn-primary btn-sm" onclick="pfBackup('')">💾 Back up the current profile now</button>
    </div>
    ${bks || '<div class="tiny">No backups yet.</div>'}
    <div class="modal-buttons">
      <button class="btn-secondary" onclick="closeModal()">Close</button>
    </div>`;
}
async function pfCreate() {
  const el = $('pf-new-name'); const name = ((el && el.value) || '').trim();
  if (!name) { toast('Type a profile name first'); return; }
  const d = await api('/api/profiles/create', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name, clone: dkChk('pf-new-clone')})});
  if (d && d.ok) { toast('👤 Profile created: ' + name); await pfFetch(); }
  else toast('✕ ' + ((d && d.error) || 'could not create the profile'));
}
async function pfActivate(id) {
  if (!window.confirm('Switch to this profile?\n\nYour current profile is saved first, then the ' +
      'other profile’s data is loaded.')) return;
  toast('switching profile…');
  const d = await api('/api/profiles/activate', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id})});
  if (d && d.ok) { toast('👤 Profile switched — reloading the window'); setTimeout(() => location.reload(), 900); }
  else toast('✕ ' + ((d && d.error) || 'could not switch'));
}
async function pfRename(id, old) {
  const name = window.prompt('New name for this profile:', old);
  if (!name) return;
  const d = await api('/api/profiles/rename', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id, name})});
  if (d && d.ok) { toast('Renamed'); await pfFetch(); } else toast('✕ ' + ((d && d.error) || 'failed'));
}
async function pfDelete(id, name) {
  if (!window.confirm('Delete the profile “' + name + '” and all of its saved data? This cannot be undone.')) return;
  const d = await api('/api/profiles/delete', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id})});
  if (d && d.ok) { toast('🗑 Deleted'); await pfFetch(); } else toast('✕ ' + ((d && d.error) || 'failed'));
}
async function pfBackup(id) {
  toast('💾 writing the backup…');
  const d = await api('/api/profiles/backup', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({id: id || ''})});
  if (d && d.ok) { toast('💾 Backup saved: ' + d.name); await pfFetch(); }
  else toast('✕ ' + ((d && d.error) || 'backup failed'));
}
async function pfRestore(name) {
  if (!window.confirm('Restore “' + name + '” into the profile you are using?\n\nWhat is there now is ' +
      'saved first, so nothing is lost. The window reloads afterwards.')) return;
  const d = await api('/api/profiles/restore', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name})});
  if (d && d.ok) { toast('⤴ Restored — reloading'); setTimeout(() => location.reload(), 900); }
  else toast('✕ ' + ((d && d.error) || 'restore failed'));
}
async function pfRestoreNew(name) {
  const d = await api('/api/profiles/restore', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name, as_new: true})});
  if (d && d.ok) { toast('⤴ Restored into a new profile'); await pfFetch(); }
  else toast('✕ ' + ((d && d.error) || 'restore failed'));
}
async function pfDelBackup(name) {
  if (!window.confirm('Delete the backup file “' + name + '”?')) return;
  const d = await api('/api/profiles/backup/delete', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({name})});
  if (d && d.ok) { toast('🗑 Backup deleted'); await pfFetch(); } else toast('✕ failed');
}

/* ═══════════════════════════════════════════════════════════════════════════
   UPGRADE 8 — SELF DIAGNOSIS & REPAIR
   ═══════════════════════════════════════════════════════════════════════════ */
let dgData = null;
async function openSelfCheck() {
  document.querySelectorAll('[data-dg-modal]').forEach(el => el.remove());
  const m = document.createElement('div'); m.className = 'modal-bg';
  m.setAttribute('data-dg-modal', '1');
  m.innerHTML = `<div class="modal" style="max-width:800px"><div id="dg-body"><div class="tiny">JMAK is checking itself…</div></div></div>`;
  $('modals').appendChild(m);
  syncBodyLock();
  await dgRun(false);
}
async function dgRun(afterRepair) {
  const d = await api('/api/diagnose');
  if (!d || d.error) { const b = $('dg-body'); if (b) b.innerHTML = '<h3>🩺 Self diagnosis</h3><div class="tiny">Could not run the diagnosis.</div>'; return; }
  dgData = d;
  const b = $('dg-body'); if (!b) return;
  const areas = {};
  (d.checks || []).forEach(c => { (areas[c.area] = areas[c.area] || []).push(c); });
  let rows = '';
  Object.keys(areas).forEach(a => {
    rows += `<div class="dg-area">${esc(a)}</div>`;
    rows += areas[a].map(c => `<div class="dg-row ${c.ok ? 'ok' : 'no'}">
        <span class="st">${c.ok ? '✔' : '✘'}</span>
        <span style="flex:1;min-width:0"><span class="nm">${esc(c.name)}</span><br>
        <span class="dt">${esc(c.detail)}</span></span>
        ${!c.ok && c.fixable ? '<span class="tb-pill ok">auto-fixable</span>' : ''}
      </div>`).join('');
  });
  b.innerHTML = `<h3>🩺 Self Diagnosis &amp; Repair</h3>
    <p style="font-size:12px">JMAK checks its own install — packages, macOS tools, data files, plugins,
      the trading modules and the MetaTrader connection — and fixes what it can, without touching
      your data.</p>
    <div class="dg-score">
      <div class="big" style="color:${d.failed ? (d.fixable ? 'var(--warning)' : 'var(--danger)') : 'var(--success)'}">${d.score}%</div>
      <div><div style="font-weight:700">${esc(d.summary)}</div>
      <div class="tiny">data folder: ${esc(d.home || '')} · checked ${esc(d.at || '')}</div></div>
    </div>
    ${d.failed ? `<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px">
        <button class="btn-primary" onclick="dgRepair()">🔧 Repair everything it can</button>
        <button class="btn-secondary" onclick="dgRun(true)">🔄 Check again</button>
      </div>` : `<div class="dk-run" style="margin-bottom:10px">✅ Everything JMAK needs is healthy.</div>`}
    ${afterRepair ? '<div id="dg-result"></div>' : ''}
    ${rows}
    <div class="modal-buttons">
      <button class="btn-secondary" onclick="dgRun(false)">🔄 Re-check</button>
      <button class="btn-secondary" onclick="closeModal()">Close</button>
    </div>`;
}
async function dgRepair() {
  toast('🔧 repairing…');
  const d = await api('/api/repair', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
  if (!d || d.error) { toast('✕ the repair could not run'); return; }
  const acts = (d.actions || []).map(a => `<div class="dg-row ${a.ok ? 'ok' : 'no'}">
      <span class="st">${a.ok ? '✔' : '✘'}</span>
      <span style="flex:1;min-width:0"><span class="nm">${esc(a.name)}</span><br>
      <span class="dt">${esc(a.detail)}</span></span></div>`).join('');
  toast('🔧 ' + (d.fixed || 0) + ' fix(es) applied — health ' + d.after.score + '%');
  await dgRun(true);
  const res = $('dg-result');
  if (res) res.innerHTML = `<div class="dk-run" style="margin-bottom:10px"><b>Repair report</b> —
      ${d.fixed || 0} fix(es) applied · health ${d.before.score}% → <b>${d.after.score}%</b>
      ${(d.reloaded || []).length ? ' · reloaded: ' + esc(d.reloaded.join(', ')) : ''}
      ${(d.still_broken || []).length ? '<br>Still needs a human hand: ' + esc(d.still_broken.join(', ')) : ''}
      ${acts || '<div class="tiny">Nothing needed fixing.</div>'}</div>`;
}

/* ═══════════════════════════════════════════════════════════════════════════
   UPGRADE 6 — HARD STOP  +  DISCONNECT
   ═══════════════════════════════════════════════════════════════════════════ */
async function hardStop() {
  const btn = $('hs-btn');
  if (btn) { btn.classList.add('armed'); btn.textContent = '🛑 stopping…'; }
  let d = {};
  try {
    d = await api('/api/hard_stop', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
  } catch (e) { d = {error: String(e)}; }
  if (d && d.ok) toast('🛑 HARD STOP — ' + (d.summary || 'JMAK stopped'));
  else toast('✕ could not stop: ' + ((d && d.error) || 'unknown'));
  tbStopPoll();
  setTimeout(() => { if (btn) { btn.classList.remove('armed'); btn.textContent = '🛑 Hard Stop'; } }, 1400);
  if ($('tb-body')) await tbFetch();
}

async function disconnectApp() {
  if (!window.confirm('Disconnect JMAK?\n\nThis stops everything, closes the port JMAK is listening on ' +
      'and closes the app. You can re-open JMAK from the JMAK app or run.command.')) return;
  toast('⏻ disconnecting…');
  try {
    await api('/api/disconnect', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
  } catch (e) {}
  setTimeout(() => {
    document.body.innerHTML = '<div style="position:fixed;inset:0;display:flex;align-items:center;' +
      'justify-content:center;flex-direction:column;gap:10px;font-family:system-ui;background:#212121;' +
      'color:#ececec"><div style="font-size:20px;font-weight:800">⏻ JMAK disconnected</div>' +
      '<div style="font-size:13px;opacity:.7">The port is closed. This window and the app are closing…</div></div>';
  }, 500);
}


/* ── UI: sidebar conversation list + drawer toggle (presentation only) ── */
function paintSessionList() {
  const box = $('session-list'); if (!box) return;
  box.innerHTML = '';
  for (const s of (sessions || [])) {
    const row = document.createElement('div');
    row.className = 'sess' + (s.current ? ' active' : '');
    const t = document.createElement('span'); t.className = 't';
    t.textContent = s.title || 'Untitled';
    const n = document.createElement('span'); n.className = 'n';
    n.textContent = s.count ? String(s.count) : '';
    row.appendChild(t); row.appendChild(n);
    row.title = s.title || '';
    row.onclick = function () { switchSession(s.id); };
    box.appendChild(row);
  }
}
function toggleSidebar() {
  if (window.innerWidth <= 860) document.body.classList.toggle('side-open');
  else document.body.classList.toggle('side-closed');
}

async function init() {
  await refreshStatus(); await refreshAgents();
  await refreshSessions(); await loadMessages();
  await loadVoiceSettings();
  pttInit();
  try {
    const sd = await api('/api/settings');
    applyStrictBadge((sd.settings || {}).super_strict);
  } catch (e) {}
  await refreshTokens();
  await refreshStrategyBadge();
  if (typeof mermaid !== 'undefined') { try { mermaid.initialize({startOnLoad: false}); } catch(e){} }
  poll();
  setInterval(refreshStatus, 5000);
  setInterval(refreshSessions, 15000);
  setInterval(refreshTokens, 5000);
}
init();
</script>
</body>
</html>'''


def _desk_runner(agent_mgr, agent_name, message, timeout=900.0):
    """Send one desk run to the agent and BLOCK until that run finishes.

    ``AgentManager.run_agent`` is asynchronous; the desk loop needs to know when
    the turn is over before it can look at the account again, so we wait on the
    callback it fires at the end of the run.
    """
    done = threading.Event(); box = {}
    def cb(out):
        box["out"] = out; done.set()
    try:
        agent_mgr.run_agent(agent_name, message, cb, long_term=False)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    finished = done.wait(timeout)
    if not finished:
        try: agent_mgr.cancel_current()
        except Exception: pass
    return bool(box.get("out")), str(box.get("out", ""))


# ── Traders Bot · background AI jobs (mode 3) ───────────────────────────────
# The AI part of mode 3 can take a while (JMAK scans the market, enters and
# manages the trade).  The HTTP request therefore starts a job and returns at
# once; the dashboard polls /api/tradersbot/job until the answer is ready.
_TB_JOBS = {}
_TB_JOBS_LOCK = threading.RLock()
_TB_JOB_TTL = 3600.0


def _tb_job_start(kind, fn):
    jid = uuid.uuid4().hex[:10]
    with _TB_JOBS_LOCK:
        _TB_JOBS[jid] = {"id": jid, "kind": kind, "state": "running", "reply": "",
                         "error": "", "started": time.time()}
    def _run():
        try:
            res = fn()
            ok, out = res[0], res[1]
            extra = res[2] if len(res) > 2 else {}
            with _TB_JOBS_LOCK:
                _TB_JOBS[jid].update({"state": "done" if ok else "empty",
                                      "reply": str(out or "")})
                if isinstance(extra, dict):
                    _TB_JOBS[jid].update(extra)
        except Exception as e:
            with _TB_JOBS_LOCK:
                _TB_JOBS[jid].update({"state": "error",
                                      "error": f"{type(e).__name__}: {e}"})
    threading.Thread(target=_run, daemon=True, name="tb-ai").start()
    return jid


def _tb_job_get(jid):
    with _TB_JOBS_LOCK:
        j = _TB_JOBS.get(str(jid or ""))
        if not j:
            return None
        return dict(j)


def _tb_jobs_gc():
    now = time.time()
    with _TB_JOBS_LOCK:
        for k in [k for k, v in _TB_JOBS.items()
                  if now - float(v.get("started", 0)) > _TB_JOB_TTL]:
            _TB_JOBS.pop(k, None)


def _tb_build_start(server, strategy_id=""):
    """Ask JMAK (the AI) to write the offline scanner script for a strategy.

    This is the ONLY AI call in the Traders Bot: JMAK writes a Python script
    that implements the user's own strategy, JMAK validates and stores it, and
    from then on the bot runs that script offline (no AI, no API tokens).
    """
    if server is None:
        return {"ok": False, "error": "no server handle", "job": ""}
    try:
        if tradersbot.build_state().get("running"):
            return {"ok": True, "already": True, "job": "",
                    "message": "JMAK is already writing a scanner script"}
    except Exception:
        pass
    agent_name = getattr(server.agent, "_last_agent_name", "") or "macOS Auto-Pilot"

    def _run():
        rep = tradersbot.build_script(
            lambda m, t: _desk_runner(server.agent, agent_name, m, t),
            agent=agent_name, strategy_id=strategy_id)
        if rep.get("ok"):
            txt = (f"JMAK wrote the scanner script for “{rep.get('strategy_name') or 'your strategy'}” — "
                   f"{rep.get('steps', 0)} step(s) reported, validated, and every scan now runs "
                   f"that script offline. No AI, no API tokens.")
            return True, txt, {"report": rep}
        if rep.get("kept_previous"):
            return False, ("JMAK could not rebuild the scanner script — the previous working "
                           "script was kept. " + str(rep.get("error") or "")), {"report": rep}
        return False, (str(rep.get("error") or "") or
                       "JMAK did not produce a scanner script this time."), {"report": rep}

    jid = _tb_job_start("build", _run)
    return {"ok": True, "job": jid, "agent": agent_name}


def _tb_hard_stop_jobs():
    """Mark every running AI job as cancelled (used by the Hard Stop)."""
    n = 0
    with _TB_JOBS_LOCK:
        for v in _TB_JOBS.values():
            if v.get("state") == "running":
                v["state"] = "stopped"
                v["error"] = "stopped by the Hard Stop"
                n += 1
    return n


def _whisper_cfg(agent) -> Optional[dict]:
    """Whisper fallback for hold-to-talk, used only when Apple Speech is not
    available.  Picks the first configured OpenAI/Groq key."""
    try:
        st = agent.settings or {}
        keys = st.get("keys") or {}
        overrides = st.get("provider_overrides") or {}
        for prov, default_base, default_model in (
                ("openai", "https://api.openai.com/v1", "whisper-1"),
                ("groq", "https://api.groq.com/openai/v1", "whisper-large-v3")):
            key = str(keys.get(prov) or "").strip()
            if not key:
                continue
            base = str((overrides.get(prov) or {}).get("base_url") or default_base).strip()
            for suffix in ("/chat/completions", "/responses", "/completions"):
                if base.endswith(suffix):
                    base = base[: -len(suffix)]
            return {"api_key": key, "base_url": base or default_base, "model": default_model}
    except Exception:
        pass
    return None


def _webview_available() -> bool:
    """True when a real native window can be opened on THIS system.

    macOS  → pywebview + Cocoa (objc / AppKit).
    Windows → pywebview + EdgeChromium (pythonnet + the WebView2 runtime).
    """
    try:
        import webview  # noqa: F401
    except Exception:
        return False
    if sys.platform == "darwin":
        try:
            import objc     # noqa: F401
            import AppKit   # noqa: F401
            return True
        except Exception:
            return False
    if os.name == "nt":
        try:
            import clr      # noqa: F401  (pythonnet — WinForms + WebView2)
        except Exception:
            return False
        try:
            import winreg
            for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    winreg.OpenKey(root, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients"
                                         r"\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}")
                    return True                    # WebView2 runtime is installed
                except OSError:
                    continue
        except Exception:
            pass
        import glob as _glob
        return bool(_glob.glob(os.path.join(os.environ.get("ProgramFiles(x86)", ""),
                                            "Microsoft", "EdgeWebView", "Application", "*")))
    return True


def run_native_window(web, url, title=None, width=1320, height=900):
    """Open JMAK in its own native window — no browser tab, no address bar.

    macOS → pywebview/Cocoa.   Windows → pywebview/EdgeChromium (WebView2), a
    real application window with the JMAK icon in the task bar.  Blocks until
    the window is closed; the HTTP server keeps running on a background thread
    so the page (and the hold-to-talk API) stays responsive.
    """
    import webview
    win = webview.create_window(
        title or f"{BRAND} — {TAGLINE}", url,
        width=width, height=height, min_size=(940, 620),
        background_color="#0f172a", text_select=True,
        confirm_close=False)
    web.window = win
    kwargs = {"debug": False}
    if sys.platform == "darwin":
        kwargs["gui"] = "cocoa"
    elif os.name == "nt":
        kwargs["gui"] = "edgechromium"
        kwargs["private_mode"] = False
        try:
            kwargs["storage_path"] = os.path.join(os.path.expanduser("~"), ".jmak", "webview")
        except Exception:
            pass
    try:
        webview.start(**kwargs)
    except TypeError:
        webview.start()
    finally:
        try: web.ptt.shutdown()
        except Exception: pass
    return 0


class WebServer:
    def __init__(self, device, agent, bus, confirm, schedules, plugins,
                 learnings, attachments, mcp, port=DEFAULT_PORT):
        self.device = device; self.agent = agent; self.bus = bus
        self.confirm = confirm; self.schedules = schedules; self.plugins = plugins
        self.learnings = learnings; self.attachments = attachments; self.mcp = mcp
        self.port = port
        # Native window (pywebview) — None when JMAK is used in a browser tab.
        self.window = None
        # the HTTP server object, so /api/disconnect can close the port
        self.httpd = None
        self._shutting_down = False
        self.scheduler = None
        # Hold-to-talk: mic + native speech recognition + global push-to-talk key.
        self.ptt = _ptt.PttEngine(
            settings_getter=lambda: (self.agent.settings.get("voice") or {}),
            notify=self._ptt_notify,
            whisper_getter=lambda: _whisper_cfg(self.agent))

    def profile_name(self) -> str:
        """Name of the profile that is in use right now (never raises)."""
        try:
            return str(profiles.current().get("name") or "Default")
        except Exception:
            return "Default"

    # ── HARD STOP ────────────────────────────────────────────────────────
    def hard_stop(self) -> dict:
        """Force-stop EVERYTHING JMAK is doing, right now.

        Nothing here changes any trading rule — it only stops work in flight:
        the agent run, the Trading-section run loop, the Traders Bot scanner,
        any AI trade job, every pending confirmation and the hold-to-talk mic.
        """
        stopped, errors = [], []

        def _do(label, fn):
            try:
                fn(); stopped.append(label)
            except Exception as e:
                errors.append(f"{label}: {type(e).__name__}: {e}")

        _do("agent run", lambda: self.agent.cancel_current())
        _do("Trading section run loop", lambda: desk.stop("hard stop"))
        _do("Traders Bot scanner", lambda: tradersbot.hard_stop("hard stop"))

        # pending confirmations must not hang the agent: answer them all "no"
        n = 0
        try:
            with self.confirm._lock:
                for _rid, pwd in list(self.confirm.pending.items()):
                    pwd["value"] = False
                    try:
                        pwd["event"].set()
                    except Exception:
                        pass
                    n += 1
        except Exception as e:
            errors.append(f"confirmations: {e}")
        if n:
            stopped.append(f"{n} pending confirmation(s)")

        n_jobs = _tb_hard_stop_jobs()
        if n_jobs:
            stopped.append(f"{n_jobs} AI trade job(s)")

        try:
            self.ptt.stop_recording(cancel=True)
            stopped.append("hold-to-talk")
        except Exception:
            pass

        try:
            self.bus.publish({"type": "hard_stop",
                              "at": time.strftime("%Y-%m-%d %H:%M:%S")})
        except Exception:
            pass

        summary = ("stopped: " + ", ".join(stopped)) if stopped else "nothing was running"
        print(f"[{BRAND}] HARD STOP — {summary}", file=sys.stderr)
        return {"ok": True, "stopped": stopped, "errors": errors,
                "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "summary": summary,
                "loop": desk.loop_status(),
                "tradersbot": tradersbot.scanner_state()}

    # ── DISCONNECT ───────────────────────────────────────────────────────
    def shutdown_everything(self) -> None:
        """Close the port JMAK listens on, then close the app itself."""
        if self._shutting_down:
            return
        self._shutting_down = True
        try: self.hard_stop()
        except Exception: pass
        time.sleep(0.35)                      # let the JSON reply leave first
        for fn in (lambda: tradersbot.stop_auto_scan(),
                   lambda: getattr(self, "scheduler", None) and self.scheduler.stop(),
                   lambda: self.ptt.shutdown()):
            try:
                fn()
            except Exception:
                pass
        try:
            if self.httpd is not None:
                self.httpd.shutdown()
                self.httpd.server_close()
                print(f"[{BRAND}] port {self.port} closed", file=sys.stderr)
        except Exception as e:
            print(f"[{BRAND}] disconnect: {e}", file=sys.stderr)
        # the native window, when JMAK runs in its own window
        try:
            if self.window is not None:
                self.window.destroy()
        except Exception:
            pass
        time.sleep(0.5)
        print(f"[{BRAND}] disconnected — closing the app", file=sys.stderr)
        sys.stdout.flush() if sys.stdout else None
        os._exit(0)

    def diagnose_context(self) -> dict:
        """Everything selfrepair.diagnose() wants to look at."""
        return {"agent": self.agent, "mcp": self.mcp, "plugins": self.plugins,
                "learnings": self.learnings, "schedules": self.schedules,
                "device": self.device}

    # ── hold-to-talk helpers ─────────────────────────────────────────────
    def _ptt_notify(self, state: dict):
        """Push a hold-to-talk state change into the native window (if any).

        Non-blocking and safe from any thread: the JS is dispatched to the
        Cocoa main thread with AppHelper.callAfter and we never wait for it.
        """
        w = self.window
        if w is None:
            return
        try:
            js = "window.__jmakPttPush && window.__jmakPttPush(%s)" % json.dumps(state)
        except Exception:
            return
        try:
            from PyObjCTools import AppHelper
            wk = getattr(getattr(w, "gui", None), "webview", None)
            if wk is not None:
                AppHelper.callAfter(lambda: wk.evaluateJavaScript_completionHandler_(js, None))
                return
        except Exception:
            pass
        try:
            threading.Thread(target=lambda: w.evaluate_js(js), daemon=True).start()
        except Exception:
            pass

    def make_handler(self):
        srv = self
        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *a): pass
            def _json(self, data, code=200):
                b = json.dumps(data, default=str).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(b)
            def _body(self):
                n = int(self.headers.get("Content-Length", 0) or 0)
                if not n: return {}
                try: return json.loads(self.rfile.read(n).decode("utf-8"))
                except Exception: return {}
            def do_GET(self):
                p = urlparse(self.path); path = p.path; qs = parse_qs(p.query)
                if path in ("/", "/index.html"):
                    b = WEB_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(b)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers(); self.wfile.write(b); return
                if path == "/api/ptt/state":
                    st = srv.ptt.state()
                    st["native_window"] = bool(srv.window is not None)
                    st["ptt_supported"] = True
                    self._json(st); return
                if path == "/api/poll":
                    since = int(qs.get("since", ["0"])[0])
                    timeout = int(qs.get("timeout", ["25"])[0])
                    events, nid = srv.bus.poll(since, timeout)
                    self._json({"events": events, "next_id": nid}); return
                if path == "/api/status":
                    d = srv.device
                    d.refresh_mode()
                    self._json({
                        "mode": d.mode,
                        "device": d.info.get("model", ""),
                        "windows": d.info.get("os", ""),
                        "os": d.info.get("os", ""),
                        "macos": d.info.get("macos", ""),
                        "serial": d.serial,
                        "platform": "macOS",
                        "arch": d.info.get("arch", ""),
                        "memory_gb": d.info.get("memory_gb", ""),
                        "acc": d.info.get("acc", ""),
                        "cli": d.info.get("cli", {}),
                        "adb_state": ("Accessibility: " +
                                      ("ready" if d.info.get("acc") == "granted"
                                       else "not granted")),
                        "theme": (srv.agent.settings.get("theme") or "dark"),
                        "profile": srv.profile_name(),
                    }); return
                if path == "/api/root/check":
                    # macOS has no root/su — this route reports whether the
                    # automation backend (Accessibility + System Events) is available.
                    d = srv.device
                    acc = d.info.get("acc") == "granted"
                    self._json({"root": acc, "acc": acc,
                                "error": "" if acc else
                                "Accessibility (System Settings → Privacy & Security → "
                                "Accessibility) is not granted to this app."})
                    return
                if path == "/api/pair":
                    # Android-only wireless ADB pairing — not available on macOS.
                    self._json({"ok": False,
                                "error": "Wireless ADB pairing is Android-only; "
                                         "the macOS app runs natively, no pairing needed."},
                               400)
                    return
                if path == "/api/connect":
                    self._json({"ok": False,
                                "error": "Wireless ADB connect is Android-only."},
                               400)
                    return
                if path == "/api/sessions":
                    out = []
                    for s in srv.agent.sessions.list_all():
                        out.append({"id": s.id, "title": s.title,
                                    "current": s.id == srv.agent.sessions.current_id,
                                    "count": len(s.messages)})
                    self._json({"sessions": out}); return
                if path == "/api/session/messages":
                    ses = srv.agent.sessions.current()
                    self._json({"messages": ses.messages if ses else [],
                                "last_run_incomplete": ses.last_run_incomplete if ses else False}); return
                if path == "/api/agents":
                    out = [{"name": n, "description": srv.agent.agents.get(n, {}).get("description", "")}
                           for n in srv.agent.get_agent_names()]
                    self._json({"agents": out}); return
                if path.startswith("/api/voice/"):
                    r = _voice.handle_route(path, {}, srv.agent, "GET")
                    if r is not None: self._json(r); return
                    self._json({"error": "unknown voice route"}, 404); return
                if path == "/api/settings":
                    s = dict(srv.agent.settings)
                    keys = dict(s.get("keys") or {})
                    s["keys"] = {p: ("•" * 10 if keys.get(p) else "") for p in PROVIDERS}
                    s["reasoning_tool_mode"] = s.get("reasoning_tool_mode", "omit")
                    s["provider_overrides"] = s.get("provider_overrides") or {}
                    s["custom_providers"] = s.get("custom_providers") or {}
                    providers_info = {k: {"label": v.get("label", k),
                                           "default_model": v.get("default_model", ""),
                                           "models": v.get("models", []),
                                           "base_url": v.get("base_url", ""),
                                           "adapter": v.get("adapter", "openai"),
                                           "key_url": v.get("key_url", "")}
                                       for k, v in PROVIDERS.items()}
                    eff_provider = srv.agent.get_default_provider()
                    eff_model = srv.agent.get_default_model(eff_provider)
                    self._json({"settings": s, "providers": providers_info,
                                "effective_provider": eff_provider,
                                "effective_model": eff_model}); return
                if path == "/api/plugins":
                    self._json({"plugins": sorted(srv.plugins.by_name),
                                "dir": PLUGINS_DIR, "errors": srv.plugins.errors,
                                "files": srv.plugins.list_files()}); return
                if path == "/api/plugins/readme":
                    self._json({"text": PLUGIN_README}); return
                if path == "/api/plugins/source":
                    name = qs.get("name", [""])[0]
                    src = srv.plugins.get_plugin_source(name)
                    if src is None: self._json({"error": "not found"}, 404); return
                    self._json({"source": src}); return
                if path == "/api/mcp":
                    self._json({"servers": srv.mcp.list(),
                                "disabled_tools": getattr(srv.mcp, "disabled", {}) or {}}); return
                if path == "/api/providers":            # reasoning_tool_guard
                    self._json({"providers": PROVIDERS,
                                "presets": sorted(_PROVIDER_PRESETS),
                                "overrides": srv.agent.settings.get("provider_overrides") or {},
                                "custom": srv.agent.settings.get("custom_providers") or {},
                                "reasoning_tool_mode": srv.agent.settings.get("reasoning_tool_mode", "omit"),
                                "reasoning_tool_modes": list(_REASONING_TOOL_MODES)}); return
                if path == "/api/mcp/tools":
                    want = qs.get("server", [""])[0]
                    out = {}
                    for _srv in srv.mcp.list():
                        nm = _srv.get("name", "")
                        if want and nm != want: continue
                        ent = {"enabled": bool(_srv.get("enabled", True)),
                               "disabled": srv.mcp.disabled_for(nm),
                               "tools": [], "error": None}
                        try:
                            # warm server -> instant; cold one (MT5 spawn ~10s) -> be patient
                            _to = 8 if srv.mcp.is_warm(nm) else 60
                            ent["tools"] = [str(t.get("name")) for t in
                                            srv.mcp._tools_for(_srv, timeout=_to)
                                            if t.get("name")]
                        except Exception as e:
                            ent["error"] = f"{type(e).__name__}: {e}"[:200]
                        out[nm] = ent
                    self._json({"servers": out}); return
                if path == "/api/schedules":
                    self._json({"schedules": srv.schedules.all()}); return
                if path == "/api/tokens":
                    self._json(srv.agent.tokens.snapshot()); return
                if path == "/api/learnings":
                    items = []
                    for k, v in srv.learnings.learnings.items():
                        e = dict(v); e["key"] = k; items.append(e)
                    items.sort(key=lambda x: x.get("ts", ""), reverse=True)
                    self._json({"learnings": items}); return
                # ── Strategy Mode + Journal (JMAK 2.4 port) ─────────────────
                if path == "/api/strategies":
                    self._json(strategy.status_dict()); return
                if path == "/api/journal":
                    try:
                        lim = int(qs.get("limit", ["200"])[0] or 200)
                    except Exception:
                        lim = 200
                    kind = qs.get("kind", [""])[0]
                    ent = strategy.read_journal(lim, kind)
                    self._json({"entries": ent, "count": len(ent),
                                "kind": kind or "all"}); return
                # ── Trading desk: signals · risk · profit target (JMAK 2.4) ──
                if path == "/api/desk":
                    self._json(desk.status_dict(srv.mcp)); return
                if path == "/api/mt5":
                    self._json(mt5auto.status_dict()); return
                # ── Traders Bot (offline scanner) ───────────────────────────
                if path == "/api/tradersbot":
                    self._json(tradersbot.status_dict(srv.mcp)); return
                if path == "/api/tradersbot/chart":
                    sid = (qs.get("id", [""])[0] or "").strip()
                    theme = (qs.get("theme", ["dark"])[0] or "dark").lower()
                    sig = tradersbot.get_signal(sid)
                    png = tradersbot.chart_png(sig, theme) if sig else None
                    if not png:
                        self._json({"error": "no chart for this signal"}, 404); return
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(png)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers(); self.wfile.write(png); return
                if path == "/api/tradersbot/job":
                    _tb_jobs_gc()
                    j = _tb_job_get(qs.get("id", [""])[0])
                    self._json(j or {"state": "missing"}); return
                if path == "/api/tradersbot/symbols":
                    # the instruments the broker offers — for the watchlist picker
                    try:
                        self._json(tradersbot.broker_symbols(srv.mcp)); return
                    except Exception as e:
                        self._json({"ok": False, "symbols": [], "count": 0,
                                    "error": str(e)}); return
                if path == "/api/tradersbot/script":
                    # the scanner script JMAK wrote for the user's strategy
                    self._json(tradersbot.script_view(str(qs.get("id", [""])[0] or ""))); return
                # ── profiles ────────────────────────────────────────────────
                if path == "/api/profiles":
                    self._json(profiles.status_dict()); return
                # ── self diagnosis ──────────────────────────────────────────
                if path == "/api/diagnose":
                    self._json(selfrepair.diagnose(srv.diagnose_context())); return
                self.send_response(404); self.end_headers()
            def do_POST(self):
                path = urlparse(self.path).path; data = self._body()
                if path == "/api/run":
                    agent = data.get("agent", "macOS Auto-Pilot")
                    inp = data.get("input", "")
                    lt = bool(data.get("long_term", False))
                    srv.agent.run_agent(agent, inp, lambda out: None, long_term=lt)
                    self._json({"ok": True}); return
                if path == "/api/cancel":
                    srv.agent.cancel_current(); self._json({"ok": True}); return
                if path == "/api/continue":
                    agent = srv.agent._last_agent_name or "macOS Auto-Pilot"
                    srv.agent.run_agent(agent,
                        "Continue from where you left off. Finish the task you were working on.",
                        lambda out: None)
                    self._json({"ok": True}); return
                if path == "/api/confirm":
                    ok = srv.confirm.answer(data.get("req_id", ""), data.get("value"))
                    self._json({"ok": ok}); return
                if path == "/api/upload":
                    try:
                        name = data.get("name", "file"); mime = data.get("type", "")
                        b64 = data.get("data", ""); raw = base64.b64decode(b64)
                        meta = srv.attachments.add(name, mime, raw)
                        self._json({"id": meta["id"], "name": meta["name"],
                                    "size": meta["size"], "mime": meta["mime"]}); return
                    except Exception as e: self._json({"error": str(e)}, 400); return
                if path == "/api/session/attach":
                    ses = srv.agent.sessions.current()
                    if ses and data.get("id"):
                        if data["id"] not in ses.attachments:
                            ses.attachments.append(data["id"])
                            if len(ses.attachments) > 30: ses.attachments = ses.attachments[-30:]
                            srv.agent.sessions.save()
                    self._json({"ok": True}); return
                if path == "/api/sessions/new":
                    s = srv.agent.sessions.create(title=data.get("title", ""))
                    self._json({"id": s.id}); return
                if path == "/api/sessions/switch":
                    self._json({"ok": srv.agent.sessions.switch(data.get("id", ""))}); return
                if path == "/api/sessions/rename":
                    self._json({"ok": srv.agent.sessions.rename(data.get("id", ""), data.get("title", ""))}); return
                if path == "/api/sessions/delete":
                    self._json({"ok": srv.agent.sessions.delete(data.get("id", ""))}); return
                # ── Strategy Mode + Journal (JMAK 2.4 port) ─────────────────
                if path == "/api/strategies/save":
                    ok, res = strategy.save_strategy(data)
                    script, build = None, {"job": "", "skipped": True}
                    if ok:
                        # The Traders Bot has no rules of its own and no compiler: the
                        # moment a strategy is saved, JMAK is asked (in the background)
                        # to write the offline scanner script that runs these steps.
                        try:
                            script = tradersbot.script_status(res.get("id", ""))
                        except Exception as e:
                            script = {"state": "error", "message": str(e)}
                        try:
                            if data.get("auto_build") is not False:
                                build = _tb_build_start(srv, res.get("id", ""))
                        except Exception as e:
                            build = {"ok": False, "error": str(e), "job": ""}
                    self._json({"ok": True, "strategy": res, "script": script,
                                "build_job": build.get("job", ""),
                                "build": build} if ok
                               else {"ok": False, "error": res}); return
                if path == "/api/strategies/delete":
                    ok, msg = strategy.delete_strategy(data.get("id", ""))
                    self._json({"ok": ok, "message": msg}); return
                if path == "/api/strategies/activate":
                    ok, res = strategy.set_active(data.get("id", ""))
                    self._json(({"ok": True, "strategy": res} if ok
                                else {"ok": False, "error": res})); return
                if path == "/api/journal/add":
                    text = " ".join(str(data.get("text") or "").split())
                    if not text:
                        self._json({"ok": False, "error": "text is required"}, 400); return
                    e = strategy.journal("note", text=text[:600], source="user")
                    self._json({"ok": bool(e)}); return
                if path == "/api/journal/clear":
                    self._json({"ok": True, "removed": strategy.clear_journal()}); return
                # ── Trading desk: signals · risk · profit target (JMAK 2.4) ──
                if path == "/api/desk/risk":
                    self._json({"ok": True, "risk": desk.save_risk(data)}); return
                if path == "/api/desk/target":
                    self._json({"ok": True, "target": desk.save_target(data)}); return
                if path == "/api/desk/run":
                    # never let the first order pay the MCP cold start
                    try:
                        if not srv.mcp.is_warm("metatrader"):
                            threading.Thread(target=srv.mcp.ensure_warm,
                                             kwargs={"name": "metatrader"},
                                             daemon=True, name="mt5-warm").start()
                    except Exception:
                        pass
                    agent_name = data.get("agent") or srv.agent._last_agent_name \
                        or "macOS Auto-Pilot"
                    ok, msg = desk.start(
                        runner=lambda m, t: _desk_runner(srv.agent, agent_name, m, t),
                        snapshot_fn=lambda: desk.snapshot(srv.mcp),
                        agent_name=agent_name,
                        extra_message=str(data.get("message") or ""))
                    self._json({"ok": ok, "message": msg,
                                "loop": desk.loop_status()}); return
                if path == "/api/desk/stop":
                    desk.stop("stopped by user")
                    try: srv.agent.cancel_current()
                    except Exception: pass
                    self._json({"ok": True, "loop": desk.loop_status()}); return
                if path == "/api/desk/signals/clear":
                    self._json({"ok": True, "removed": desk.clear_signals()}); return
                if path == "/api/mt5/save":
                    cfg = mt5auto.save_config(data)
                    self._json({"ok": True, "config": {
                        "login": cfg.get("login", ""), "server": cfg.get("server", ""),
                        "has_password": bool(cfg.get("password")),
                        "terminal_path": cfg.get("terminal_path", "")}}); return
                if path == "/api/mt5/connect":
                    threading.Thread(target=mt5auto.auto_setup,
                                     args=(srv.mcp,),
                                     kwargs={"force": bool(data.get("force", False))},
                                     daemon=True).start()
                    self._json({"ok": True, "started": True,
                                "status": mt5auto.status_dict()}); return
                if path == "/api/ptt/down":
                    # Never block this request: the very first hold can sit for
                    # a while behind macOS permission dialogs.  The recording
                    # itself is started on a worker thread (and /api/ptt/up
                    # cancels it if the button is released first).
                    src = str(data.get("source") or "ui")
                    if not srv.ptt.settings().get("ptt_enabled", True):
                        self._json({"ok": False,
                                    "error": "Hold-to-talk is turned off in Settings"}); return
                    threading.Thread(target=lambda: srv.ptt.start_recording(source=src),
                                     daemon=True, name="ptt-start").start()
                    self._json({"ok": True, "starting": True}); return
                if path == "/api/ptt/up":
                    r = srv.ptt.stop_recording(cancel=bool(data.get("cancel")))
                    self._json(r); return
                if path == "/api/ptt/cancel":
                    self._json(srv.ptt.stop_recording(cancel=True)); return
                if path.startswith("/api/voice/"):
                    r = _voice.handle_route(path, data, srv.agent, "POST")
                    if r is not None:
                        if path == "/api/voice/settings":
                            try: srv.ptt.reload_settings()
                            except Exception: pass
                        self._json(r); return
                    self._json({"error": "unknown voice route"}, 404); return
                if path == "/api/settings":
                    s = srv.agent.settings
                    if "theme" in data:
                        s["theme"] = "light" if str(data["theme"]).lower() == "light" else "dark"
                    for k in ("auto_confirm", "dry_run", "supervisor",
                              "brain_improvements", "adaptive_thinking",
                              "super_strict", "plan_mode", "token_meter"):
                        if k in data: s[k] = bool(data[k])
                    if "thinking_effort" in data: s["thinking_effort"] = data["thinking_effort"]
                    # reasoning_tool_guard: what to do with reasoning_effort when tools are attached
                    if "reasoning_tool_mode" in data:
                        _rtm = str(data["reasoning_tool_mode"] or "omit").lower()
                        if _rtm not in ("omit", "none", "keep", "responses"):
                            _rtm = "omit"
                        s["reasoning_tool_mode"] = _rtm
                    # reasoning_tool_guard: manual endpoint config for every provider
                    if "provider_overrides" in data and isinstance(data["provider_overrides"], dict):
                        ov = dict(s.get("provider_overrides") or {})
                        for p, fields in data["provider_overrides"].items():
                            if p not in PROVIDERS and p not in _PROVIDER_PRESETS:
                                continue
                            if not isinstance(fields, dict):
                                continue
                            if fields.get("_clear"):
                                ov.pop(p, None); continue
                            cur = dict(ov.get(p) or {})
                            for f in PROVIDER_OVERRIDE_FIELDS:
                                if f not in fields: continue
                                v = fields[f]
                                if f == "adapter" and v not in ("openai", "anthropic", "gemini"):
                                    continue
                                if f in ("models", "vision_models") and isinstance(v, str):
                                    v = [x.strip() for x in v.split(",") if x.strip()]
                                if isinstance(v, str): v = v.strip()
                                if v in ("", None, []):
                                    cur.pop(f, None)
                                else:
                                    cur[f] = v
                            if cur: ov[p] = cur
                            else: ov.pop(p, None)
                        s["provider_overrides"] = ov
                    if "custom_providers" in data and isinstance(data["custom_providers"], dict):
                        cp = dict(s.get("custom_providers") or {})
                        for p, fields in data["custom_providers"].items():
                            p = str(p or "").strip()
                            if not p or p in _PROVIDER_PRESETS or not isinstance(fields, dict):
                                continue
                            if fields.get("_delete"):
                                cp.pop(p, None); continue
                            ent = dict(cp.get(p) or {})
                            for f in ("label", "base_url", "default_model", "key_env", "key_url"):
                                if f in fields: ent[f] = str(fields[f] or "").strip()
                            if "adapter" in fields:
                                ent["adapter"] = fields["adapter"] if fields["adapter"] in ("openai", "anthropic", "gemini") else "openai"
                            for f in ("models", "vision_models"):
                                if f in fields:
                                    v = fields[f]
                                    if isinstance(v, str): v = [x.strip() for x in v.split(",") if x.strip()]
                                    ent[f] = v or []
                            if (ent.get("base_url") or "").strip():
                                cp[p] = ent
                        s["custom_providers"] = cp
                    if "max_subagents" in data:
                        try: s["max_subagents"] = max(1, min(20, int(data["max_subagents"])))
                        except Exception: pass
                    if "max_rounds" in data:
                        try: s["max_rounds"] = max(1, min(200, int(data["max_rounds"])))
                        except Exception: pass
                    if "long_term_max_rounds" in data:
                        try: s["long_term_max_rounds"] = max(1, min(500, int(data["long_term_max_rounds"])))
                        except Exception: pass
                    if "default_provider" in data:
                        p = str(data["default_provider"] or "").strip()
                        if p in PROVIDERS:
                            s["default_provider"] = p
                    if "default_model" in data:
                        s["default_model"] = str(data["default_model"] or "").strip()
                    if "keys" in data and isinstance(data["keys"], dict):
                        cur = dict(s.get("keys") or {})
                        for p, v in data["keys"].items():
                            if v and not v.startswith("•"): cur[p] = v
                        s["keys"] = cur
                    # reasoning_tool_guard: user-settable tool budget
                    if "max_tools" in data:
                        try:
                            mt = int(data["max_tools"])
                            if mt > 0: s["max_tools"] = mt
                            else: s.pop("max_tools", None)
                        except Exception: pass
                    if "voice" in data and isinstance(data["voice"], dict):
                        cur = dict(s.get("voice") or {})
                        cur.update(data["voice"])
                        s["voice"] = _voice.coerce_settings(cur)
                    s["voice"] = _voice.coerce_settings(s.get("voice", {}))
                    srv.agent.save_settings()
                    srv.agent.apply_defaults_to_agents()
                    srv.confirm.auto_yes = bool(s.get("auto_confirm", False))
                    try: srv.ptt.reload_settings()
                    except Exception: pass
                    self._json({"ok": True}); return
                if path == "/api/plugins/reload":
                    srv.plugins.load_all()
                    self._json({"plugins": sorted(srv.plugins.by_name)}); return
                if path == "/api/plugins/import":
                    ok, msg = srv.plugins.import_from_content(
                        data.get("filename", "plugin.py"), data.get("content", ""))
                    self._json({"ok": ok, "msg": msg,
                                "plugins": sorted(srv.plugins.by_name)}); return
                if path == "/api/plugins/edit":
                    name = data.get("name", "")
                    src = srv.plugins.get_plugin_source(name)
                    if src is None: self._json({"ok": False, "error": "plugin not found"}, 404); return
                    path_ = srv.plugins.files.get(name)
                    ok, msg = srv.plugins.import_from_content(
                        os.path.basename(path_), data.get("content", ""))
                    self._json({"ok": ok, "msg": msg}); return
                if path == "/api/plugins/delete":
                    ok, msg = srv.plugins.delete_plugin(data.get("name", ""))
                    self._json({"ok": ok, "msg": msg}); return
                if path == "/api/mcp/add":
                    srv.mcp.add(data.get("name", ""), data.get("command", ""),
                                 data.get("args"), data.get("env"))
                    self._json({"ok": True}); return
                if path == "/api/mcp/update":
                    ok = srv.mcp.update(data.get("name", ""),
                                        command=data.get("command", ""),
                                        args=data.get("args") or [])
                    self._json({"ok": ok}); return
                if path == "/api/mcp/delete":
                    srv.mcp._procs_cache = {}
                    self._json({"ok": srv.mcp.remove(data.get("name", ""))}); return
                if path == "/api/providers/preview":   # reasoning_tool_guard
                    _p = str(data.get("provider") or srv.agent.get_default_provider())
                    _m = str(data.get("model") or srv.agent.get_default_model(_p))
                    _mode = str(data.get("mode") or srv.agent.settings.get("reasoning_tool_mode", "omit"))
                    _eff = str(data.get("effort") or "high")
                    _with_tools = bool(data.get("tools", True))
                    _meta = PROVIDERS.get(_p) or {}
                    _think = _build_thinking_params(_p, _m, _eff)
                    _sent = reasoning_effort_for(_think, [{"name": "x"}] if _with_tools else [],
                                                 mode=_mode)
                    _url = _meta.get("base_url") or {
                        "anthropic": "https://api.anthropic.com/v1/messages",
                        "gemini": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    }.get(_meta.get("adapter", "openai"),
                          "https://api.openai.com/v1/chat/completions")
                    if (_mode == "responses" and _with_tools
                            and _meta.get("adapter", "openai") == "openai"):
                        _url = endpoint_for(_url, "responses")
                    self._json({"ok": True, "url": _url, "model": _m,
                                "tools_attached": _with_tools,
                                "thinking_built": _think,
                                "thinking_sent": _sent,
                                "reasoning_effort_sent": bool(_sent and "reasoning_effort" in _sent),
                                "mode": _mode}); return
                if path == "/api/mcp/tool_toggle":
                    ok = srv.mcp.set_tool_disabled(data.get("server", ""),
                                                   data.get("tool", ""),
                                                   bool(data.get("disabled", True)))
                    self._json({"ok": ok,
                                "disabled_tools": getattr(srv.mcp, "disabled", {}) or {}}); return
                if path == "/api/mcp/tools_set":
                    ok = srv.mcp.set_disabled_tools(data.get("server", ""),
                                                    data.get("disabled") or [])
                    self._json({"ok": ok,
                                "disabled_tools": getattr(srv.mcp, "disabled", {}) or {}}); return
                if path == "/api/mcp/tools_clear":
                    ok = srv.mcp.clear_disabled(data.get("server", ""))
                    self._json({"ok": ok,
                                "disabled_tools": getattr(srv.mcp, "disabled", {}) or {}}); return
                if path == "/api/schedules/new":
                    try:
                        run_at = data.get("run_at", "")
                        m = re.match(r"in\s+(\d+)\s*([mh])", str(run_at).lower())
                        if m:
                            n, unit = int(m.group(1)), m.group(2)
                            dt = datetime.now() + (timedelta(minutes=n) if unit == "m" else timedelta(hours=n))
                            run_at = dt.isoformat(timespec="seconds")
                        else:
                            try:
                                dt = datetime.strptime(run_at.replace("T", " ")[:16], "%Y-%m-%d %H:%M")
                                run_at = dt.isoformat(timespec="seconds")
                            except Exception: pass
                        s = srv.schedules.add(agent=data.get("agent", "macOS Auto-Pilot"),
                                               input_=data.get("input", ""),
                                               run_at=run_at, repeat=data.get("repeat", "none"))
                        self._json({"ok": True, "id": s["id"]}); return
                    except Exception as e:
                        self._json({"ok": False, "error": str(e)}, 400); return
                if path == "/api/schedules/delete":
                    srv.schedules.remove(data.get("id", "")); self._json({"ok": True}); return
                if path == "/api/learnings/delete":
                    self._json({"ok": srv.learnings.remove(data.get("key", ""))}); return

                # ══ Traders Bot (offline · no AI · no API tokens) ═══════════
                if path == "/api/tradersbot/settings":
                    try:
                        cfg = tradersbot.save_settings(data)
                        if bool(cfg.get("auto_scan")) and not tradersbot.scanner_state().get("running"):
                            tradersbot.start_auto_scan(srv.mcp)
                        if not bool(cfg.get("auto_scan")):
                            tradersbot.stop_auto_scan()
                        self._json({"ok": True, "settings": cfg}); return
                    except Exception as e:
                        self._json({"ok": False, "error": str(e)}, 400); return
                if path in ("/api/tradersbot/build", "/api/tradersbot/compile"):
                    # THE AI REQUEST: JMAK writes the offline scanner script for the
                    # user's strategy.  ("compile" is the old name of this endpoint —
                    # there is no compiler any more, it now asks JMAK too.)
                    try:
                        self._json(_tb_build_start(srv, str(data.get("id") or ""))); return
                    except Exception as e:
                        self._json({"ok": False, "error": str(e)}, 400); return
                if path == "/api/tradersbot/script/delete":
                    try:
                        self._json(tradersbot.delete_script(str(data.get("id") or ""))); return
                    except Exception as e:
                        self._json({"ok": False, "error": str(e)}, 400); return
                if path == "/api/tradersbot/scan":
                    try:
                        res = tradersbot.scan(srv.mcp, symbols=data.get("symbols"))
                        self._json(res); return
                    except Exception as e:
                        self._json({"ok": False, "error": str(e),
                                    "found": [], "errors": [str(e)]}); return
                if path == "/api/tradersbot/auto":
                    on = bool(data.get("on", True))
                    if on:
                        tradersbot.start_auto_scan(srv.mcp)
                    else:
                        tradersbot.stop_auto_scan()
                    self._json({"ok": True, "on": on,
                                "scanner": tradersbot.scanner_state()}); return
                if path == "/api/tradersbot/enter":
                    sig = tradersbot.get_signal(data.get("id", ""))
                    if not sig:
                        self._json({"ok": False, "error": "signal not found"}, 404); return
                    try:
                        if not srv.mcp.is_warm("metatrader"):
                            threading.Thread(target=srv.mcp.ensure_warm,
                                             kwargs={"name": "metatrader"},
                                             daemon=True, name="mt5-warm").start()
                    except Exception:
                        pass
                    self._json(tradersbot.enter(srv.mcp, sig)); return
                if path == "/api/tradersbot/enter_all":
                    self._json(tradersbot.enter_all(srv.mcp)); return
                if path == "/api/tradersbot/signals/clear":
                    self._json({"ok": True, "removed": tradersbot.clear_signals()}); return
                if path == "/api/tradersbot/signal/delete":
                    self._json({"ok": tradersbot.delete_signal(data.get("id", ""))}); return
                if path == "/api/tradersbot/drawings/add":
                    try:
                        self._json({"ok": True,
                                    "drawing": tradersbot.add_drawing(data)}); return
                    except Exception as e:
                        self._json({"ok": False, "error": str(e)}, 400); return
                if path == "/api/tradersbot/drawings/delete":
                    self._json({"ok": tradersbot.delete_drawing(data.get("id", ""))}); return
                if path == "/api/tradersbot/ai":
                    # MODE 3 — hand the offline signal to the JMAK agent
                    sig = tradersbot.get_signal(data.get("id", ""))
                    if sig is None and data.get("id"):
                        self._json({"ok": False, "error": "signal not found"}, 404); return
                    cfg = tradersbot.settings()
                    agent_name = srv.agent._last_agent_name or "macOS Auto-Pilot"
                    msg = tradersbot.ai_message(sig, cfg)
                    tradersbot.set_ai_state(running=True, agent=agent_name,
                                            message=(sig or {}).get("id", "")[:40],
                                            started=time.time())
                    if sig:
                        tradersbot.upsert_signal({"id": sig["id"], "status": "sent-to-ai",
                                                  "ai_at": time.strftime("%Y-%m-%d %H:%M:%S")})
                    def _run_ai():
                        try:
                            return _desk_runner(srv.agent, agent_name, msg, 900.0)
                        finally:
                            tradersbot.set_ai_state(running=False)
                    jid = _tb_job_start("signal", _run_ai)
                    self._json({"ok": True, "job": jid, "agent": agent_name}); return
                if path == "/api/tradersbot/chat":
                    text = " ".join(str(data.get("text") or "").split())[:4000]
                    if not text:
                        self._json({"ok": False, "error": "type a message first"}, 400); return
                    cfg = tradersbot.settings()
                    agent_name = srv.agent._last_agent_name or "macOS Auto-Pilot"
                    sigs = [x for x in tradersbot.read_signals(50)
                            if x.get("status") in ("watching", "entered", "sent-to-ai")][-3:]
                    ctx = ""
                    if sigs:
                        ctx = ("\n\nCurrent Traders Bot dashboard (" +
                               tradersbot.MODE_LABELS.get(cfg.get("mode", "scanner"), "") + "):\n" +
                               "\n".join(
                                   f"  - {x.get('symbol')} {x.get('side')} {x.get('timeframe')} "
                                   f"status={x.get('status')} entry={x.get('entry')} "
                                   f"stop={x.get('sl')} target={x.get('tp')} "
                                   f"confidence={x.get('confidence')}% "
                                   f"checks={x.get('steps_passed')}/{x.get('steps_total')}"
                                   for x in sigs))
                    msg = ("TRADERS BOT — the user is talking to you directly while trading. "
                           "Answer in plain English and act on what they ask: you may scan "
                           "the market, enter a trade, move a stop, close a trade or manage "
                           "an open position with MetaTrader 5. Obey the RISK RULES.\n\n"
                           "USER: " + text + ctx + "\n\n" +
                           (desk.risk_summary() or ""))
                    tradersbot.set_ai_state(running=True, agent=agent_name, message=text[:40],
                                            started=time.time())
                    def _run_chat():
                        try:
                            return _desk_runner(srv.agent, agent_name, msg, 900.0)
                        finally:
                            tradersbot.set_ai_state(running=False)
                    jid = _tb_job_start("chat", _run_chat)
                    self._json({"ok": True, "job": jid, "agent": agent_name}); return

                # ══ profiles ═══════════════════════════════════════════════
                if path == "/api/profiles/create":
                    self._json(profiles.create(data.get("name", ""),
                                               clone_current=bool(data.get("clone")),
                                               note=data.get("note", ""))); return
                if path == "/api/profiles/rename":
                    self._json(profiles.rename(data.get("id", ""), data.get("name", ""))); return
                if path == "/api/profiles/delete":
                    self._json(profiles.delete(data.get("id", ""))); return
                if path == "/api/profiles/activate":
                    self._json(profiles.activate(data.get("id", ""))); return
                if path == "/api/profiles/backup":
                    self._json(profiles.backup(data.get("id", ""),
                                               label=data.get("label", ""))); return
                if path == "/api/profiles/restore":
                    self._json(profiles.restore_backup(data.get("name", ""),
                                                       pid=data.get("id", ""),
                                                       as_new=bool(data.get("as_new")))); return
                if path == "/api/profiles/backup/delete":
                    self._json(profiles.delete_backup(data.get("name", ""))); return

                # ══ self diagnosis & repair ════════════════════════════════
                if path == "/api/repair":
                    try:
                        self._json(selfrepair.repair(srv.diagnose_context(),
                                                     also_optional=bool(data.get("optional"))))
                    except Exception as e:
                        self._json({"ok": False, "error": str(e)}, 500)
                    return

                # ══ HARD STOP ══════════════════════════════════════════════
                if path == "/api/hard_stop":
                    self._json(srv.hard_stop()); return

                # ══ DISCONNECT (close the port, then the app) ══════════════
                if path == "/api/disconnect":
                    self._json({"ok": True, "port": srv.port})
                    threading.Thread(target=srv.shutdown_everything, daemon=True,
                                     name="jmak-disc").start()
                    return

                self.send_response(404); self.end_headers()
        return H

    def serve_forever(self):
        """Bind the HTTP server.

        If the requested port is already taken (another JMAK or an unrelated
        app is listening there) we don't crash with a raw traceback — we say
        who holds it and fall back to the next free port, updating self.port
        so the caller prints the right URL.
        """
        # Port 0 → OS hands us a free ephemeral port.
        last_err = None
        for attempt in range(2):
            try:
                srv = ThreadingHTTPServer(("127.0.0.1", self.port), self.make_handler())
                self.port = srv.server_address[1]
                self.httpd = srv
                return srv
            except OSError as e:
                last_err = e
                if attempt == 0 and getattr(e, "errno", None) == 48:  # EADDRINUSE
                    print(f"[{BRAND}] port {self.port} is already in use — "
                          f"picking a free port instead", file=sys.stderr)
                    self.port = 0
                    continue
                break
        raise last_err


def install_home_shortcut(script_path):
    """Write a double-clickable launcher into <JMAK_HOME>/shortcuts.

    Windows → JMAK.cmd (starts JMAK in its own window, no console left behind).
    macOS   → JMAK.command.
    """
    os.makedirs(SHORTCUTS_DIR, exist_ok=True)
    workdir = os.path.dirname(os.path.abspath(script_path))
    if os.name == "nt":
        launcher = os.path.join(SHORTCUTS_DIR, "JMAK.cmd")
        try:
            exe = sys.executable
            pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
            with open(launcher, "w", encoding="utf-8", newline="\r\n") as f:
                f.write("@echo off\n")
                f.write("rem JMAK — double-click launcher (Windows)\n")
                f.write(f'cd /d "{workdir}"\n')
                f.write(f'start "" "{(pyw if os.path.exists(pyw) else exe)}" '
                        f'"{os.path.abspath(script_path)}" %*\n')
            print(f"[{BRAND}] shortcut: {launcher}", file=sys.stderr)
        except Exception as e:
            print(f"[{BRAND}] shortcut failed: {e}", file=sys.stderr)
        return
    launcher = os.path.join(SHORTCUTS_DIR, "JMAK.command")
    try:
        with open(launcher, "w", encoding="utf-8") as f:
            f.write("#!/bin/zsh\n")
            f.write("# JMAK — double-click launcher (macOS)\n")
            f.write(f'cd "{workdir}" || exit 1\n')
            f.write(f'exec "{sys.executable}" "{os.path.abspath(script_path)}" "$@"\n')
        os.chmod(launcher, 0o755)
        print(f"[{BRAND}] shortcut: {launcher}", file=sys.stderr)
    except Exception as e: print(f"[{BRAND}] shortcut failed: {e}", file=sys.stderr)

def open_browser(url):
    """Open the URL in the default browser — only used with --browser / --no-native."""
    if os.name == "nt":
        try:
            os.startfile(url)          # Windows shell — default browser
            return
        except Exception as e:
            print(f"[{BRAND}] browser: {e}", file=sys.stderr)
    try:
        subprocess.Popen(["open", url], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=_NW)          # /usr/bin/open on macOS
    except Exception as e:
        try: webbrowser.open(url)
        except Exception:
            print(f"[{BRAND}] browser: {e}", file=sys.stderr)
            print(f"[{BRAND}] open manually: {url}", file=sys.stderr)

def print_pairing_guide():
    print(f"""
╭──────────────────────────────────────────────────────────╮
│  {BRAND}: macOS setup — what JMAK uses                     │
╰──────────────────────────────────────────────────────────╯

  There is nothing to pair: JMAK runs natively on this Mac.

  Everything it needs ships with macOS:
    1. Accessibility (System Settings → Privacy & Security)  ui_dump / find_element / click_text
    2. Screen Recording                                      screenshot / read_screen
    3. osascript + System Events                             keyboard, apps, windows
    4. Vision OCR (pyobjc)                                   read_screen
    5. /bin/zsh                                              the shell tool

  Optional:
    brew install cliclick     # mouse + keyboard automation (tap / swipe / scroll)
    pip3 install pyobjc-framework-Vision pyobjc-framework-ApplicationServices
""", file=sys.stderr)

def headless(agent, confirm, agent_name, user_input):
    confirm.auto_yes = True
    done = threading.Event(); result = {"out": ""}
    def cb(out): result["out"] = out; done.set()
    agent.run_agent(agent_name, user_input, cb)
    done.wait(timeout=900)
    print(result["out"]); return 0

def selftest():
    print(f"{VERSION} — selftest")
    print("=" * 60)
    print(f"\n[1] Environment")
    print(f"    termux={_is_termux()} requests={REQUESTS_OK} Pillow={PIL_OK} ET={ET_OK}")
    print(f"\n[2] Device")
    d = WindowsDevice(); print(f"    mode={d.mode} info={d.info}")
    print(f"\n[3] Tools")
    names = [t["name"] for t in ANDROID_TOOLS]
    assert len(names) == len(set(names)), "duplicate tool names"
    print(f"    {len(names)} unique tools")
    new_tools = ["list_attachments", "read_attachment", "view_attachment",
                  "spawn_subagent", "spawn_subagent_batch",
                  "create_chart", "create_diagram", "create_html_view",
                  "open_app_connector", "list_app_connectors",
                  "recall_similar_tasks"]
    for r in new_tools: assert r in names, f"missing new tool: {r}"
    print(f"    all {len(new_tools)} new feature tools present")
    print(f"\n[4] Learning store")
    ls = LearningStore(); print(f"    {len(ls.learnings)} learned approaches")
    print(f"\n[5] Attachments")
    a = AttachmentStore(); print(f"    {len(a.list())} attachments on disk")
    print(f"\n[6] MCP")
    mcp = MCPManager(); print(f"    {len(mcp.list())} configured servers")
    print(f"\n[7] Plugins")
    pm = PluginManager()
    print(f"    {len(pm.by_name)} loaded, {len(pm.list_files())} files")
    print(f"\n[8] App connectors")
    print(f"    {len(APP_CONNECTORS)} built-in: {list(APP_CONNECTORS.keys())}")
    print(f"\n[9] Adaptive thinking")
    am = AgentManager(d, EventBus(), ConfirmationBroker(EventBus()), pm, ls, a, mcp)
    for inp in ["hi", "take a screenshot", "analyze my browsing history and plan improvements"]:
        eff = am._compute_thinking_effort(inp)
        print(f"    '{inp[:40]}...' → {eff}")
    print(f"\n[10] Effective default provider/model")
    print(f"    provider={am.get_default_provider()} model={am.get_default_model()}")
    print(f"\n[11] Task planning + supervisor gate")
    plan = TaskPlan("write a file then verify it", ["write /tmp/x", "verify /tmp/x exists"])
    assert not plan.all_done(), "fresh plan must not be done"
    ok1, msg1 = plan.update(1, "done", "")
    assert not ok1 and "evidence" in msg1.lower(), "done without evidence must be refused"
    ok2, _ = plan.update(1, "done", "wrote /tmp/x (12 bytes)")
    assert ok2 and not plan.all_done()
    ok3, _ = plan.update(2, "done", "ls shows /tmp/x")
    assert ok3 and plan.all_done()
    am.settings["supervisor"] = True
    gate_ctx = {"plan": TaskPlan("g", ["a", "b"]), "plan_required": True}
    b1 = am._completion_block(gate_ctx, pending_mutations=0)
    assert b1 and "NOT complete" in b1, "incomplete plan must block completion"
    gate_ctx["plan"].update(1, "done", "proof"); gate_ctx["plan"].update(2, "done", "proof")
    b2 = am._completion_block(gate_ctx, pending_mutations=2)
    assert b2 and "NOT verified" in b2, "unverified mutation must block completion"
    b3 = am._completion_block(gate_ctx, pending_mutations=0)
    assert b3 is None, "verified + all steps done must allow completion"
    b4 = am._completion_block({"plan": TaskPlan(), "plan_required": True}, 0)
    assert b4 and "plan_task" in b4, "missing plan must block completion"
    assert am._needs_plan("open Spotify") is False
    assert am._needs_plan("download the file and then install it") is True
    assert am._needs_plan("hi") is False
    okp, outp = am._core_tool("plan_task", {"goal": "t", "steps": ["one", "two"]}, None,
                              {"plan": TaskPlan()})
    assert okp and "1. one" in outp
    oku, outu = am._core_tool("update_step", {"id": 1, "status": "done", "evidence": ""},
                              None, {"plan": TaskPlan("t", ["one", "two"])})
    assert not oku, "update_step must refuse done without evidence"
    print(f"    evidence required · supervisor blocks: incomplete plan, unverified mutation, missing plan")
    print(f"    plan_task/update_step wired · _needs_plan('download X and then install it')=True")
    print(f"\n[12] Real-time token burner")
    tt = TokenTracker()
    tt.start_run("openai", "gpt-4o-mini")
    assert tt.snapshot()["run"]["total_tokens"] == 0
    st = tt.add("openai", "gpt-4o-mini", {"prompt_tokens": 1000, "completion_tokens": 500,
                                           "estimated": False})
    exp = 1000 / 1e6 * 0.15 + 500 / 1e6 * 0.60
    assert st["run"]["total_tokens"] == 1500 and st["run"]["calls"] == 1
    assert abs(st["run"]["cost_usd"] - exp) < 1e-9, (st["run"]["cost_usd"], exp)
    assert st["burn_rate_per_min"] >= 1500, st["burn_rate_per_min"]
    assert st["session"]["total_tokens"] == 1500
    st = tt.add("openai", "gpt-4o-mini", {"prompt_tokens": 500, "completion_tokens": 100})
    assert st["run"]["total_tokens"] == 2100 and st["session"]["total_tokens"] == 2100
    assert price_for("claude-sonnet-4-5-20250929") == MODEL_PRICING["claude-sonnet-4-5"]
    assert price_for("unknown-model-xyz") == DEFAULT_PRICING
    print(f"    1500 tok on gpt-4o-mini = ${exp:.6f} · burn={st['burn_rate_per_min']}/min · "
          f"calls={st['run']['calls']} · session={st['session']['total_tokens']}")
    print(f"    dated-snapshot pricing lookup OK · unknown-model fallback OK")
    print(f"\n[13] Super Strict mode")
    am.settings["super_strict"] = True
    assert am._compute_thinking_effort("hi") == "high", "super strict must force high effort"
    am.settings["super_strict"] = False
    names13 = {t["name"] for t in ANDROID_TOOLS}
    assert {"plan_task", "update_step", "get_plan"} <= names13, "planner tools missing"
    assert "SUPER STRICT" in SUPER_STRICT_PROMPT.upper()
    assert "plan_task" in PLAN_PROMPT
    assert shell_verifies("ls -la /tmp") and not shell_verifies("rm -rf /tmp/x")
    print(f"    effort forced to high · planner tools in schema · verify detector OK")
    print(f"\n[14] Trading section (Strategy Mode) + journal")
    _sr = strategy.StrategyRun({"id": "selftest", "name": "selftest",
                                "steps": [{"text": "one"}, {"text": "two"}]})
    assert _sr.mark_done(2, "x")[0] is False, "a step must not be skippable"
    assert _sr.mark_done(1, "")[0] is False, "evidence must be required"
    assert _sr.mark_done(1, "proof")[0] and _sr.mark_done(2, "proof")[0]
    assert _sr.all_done() and not _sr.gate_message()
    assert "ACTIVE STRATEGY (hard gate)" in _sr.prompt_block()
    assert {"strategy_status", "strategy_step_done", "strategy_step_fail"} == \
        {t["name"] for t in strategy.tool_schemas()}
    assert {"journal_note", "journal_read"} <= {t["name"] for t in WIN_TOOLS}
    print("    step gate: skip refused · evidence required · gate closes when done")
    print(f"    journal: {len(strategy.read_journal(1))} entries on disk")
    print(f"\n[15] Trading desk — signal terminal · risk manager · profit target")
    _tmp = tempfile.mkdtemp(prefix="jmak_desk_selftest_")
    _old_home = os.environ.get("JMAK_HOME")
    os.environ["JMAK_HOME"] = _tmp
    try:
        desk.reset_all()
        _r = desk.save_risk({"sl_pct": 0.5, "tp_pct": 1.0, "risk_per_trade_pct": 1.0,
                             "cooldown_minutes": 0, "max_trades_per_day": 1})
        assert _r["sl_pct"] == 0.5 and _r["max_trades_per_day"] == 1
        _sl, _tp = desk.sl_tp_for("BUY", 1.1000)
        assert abs(_sl - 1.0945) < 1e-9 and abs(_tp - 1.111) < 1e-9, (_sl, _tp)
        _size = desk.position_size(5000, 1.10, _sl, "EURUSD")
        assert _size > 0 and _size <= 1.0, _size
        _ok, _why = desk.check_order("mcp_place_market_order",
                                     {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"})
        assert _ok, _why
        _sig = desk.observe_tool("mcp_place_market_order",
                                 {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"}, True,
                                 json.dumps({"success": True, "message": "ok",
                                             "data": {"order": 4242, "price": 1.05}}))
        assert _sig and _sig["status"] == "posted" and _sig["ticket"] == 4242, _sig
        assert desk.read_signals(5) and "BUY EURUSD" in desk.signal_line(_sig)
        _ok2, _why2 = desk.check_order("mcp_place_market_order",
                                       {"symbol": "EURUSD", "volume": 0.01, "type": "BUY"})
        assert not _ok2 and "max trades per day" in _why2.lower(), _why2
        _msg = desk.run_message({"run_id": "run_se", "strategy_name": "S",
                                 "steps": [{"text": "step one"}], "kind": "percent",
                                 "value": 5.0, "profit_pct": 0.0, "trades": 0})
        assert "step one" in _msg and "RISK RULES" in _msg
        assert "RISK RULES" in desk.prompt_block()
        _cfg = mt5auto.save_config({"login": "123", "password": "p", "server": "S"})
        assert mt5auto.has_credentials(_cfg)
        _rep = mt5auto.status_dict()
        assert "state" in _rep and _rep["package"] == "metatrader-mcp-server"
        print("    signal posted on trade · risk gate refuses the 2nd trade · "
              "SL/TP sizing OK · MT5 auto-setup report OK")
    finally:
        desk.reset_all()
        if _old_home is None: os.environ.pop("JMAK_HOME", None)
        else: os.environ["JMAK_HOME"] = _old_home
        shutil.rmtree(_tmp, ignore_errors=True)
    print(f"\n[16] Upgrades — Traders Bot · profiles · self-repair · themes")
    _tmp2 = tempfile.mkdtemp(prefix="jmak_upgrade_selftest_")
    _old2 = os.environ.get("JMAK_HOME")
    os.environ["JMAK_HOME"] = _tmp2
    try:
        # ── Traders Bot: three offline modes, a real signal, a real chart ──
        assert tradersbot.MODES == ("scanner", "entry", "ai")
        _rows, _p = [], 1.10000
        def _add(o, h, l, c):
            _rows.append({"time": "t%d" % len(_rows), "open": round(o, 6),
                          "high": round(h, 6), "low": round(l, 6),
                          "close": round(c, 6), "volume": 100})
        for _ in range(150):
            _o = _p; _c = _o + 0.00012; _add(_o, _c + 0.00008, _o - 0.00008, _c); _p = _c
        for _ in range(12):
            _o = _p; _c = _o - 0.00012; _add(_o, _o + 0.00006, _c - 0.00006, _c); _p = _c
        _ref = _rows[-2]["high"]; _o = _ref + 0.00060; _c = _o + 0.00080
        _add(_o, _c + 0.00020, _o - 0.00010, _c); _p = _c
        for _ in range(8):
            _o = _p; _c = _o + 0.00010; _add(_o, _c + 0.00006, _o - 0.00004, _c); _p = _c
        # The Traders Bot has NO built-in rule set and NO strategy compiler: the
        # rules are the user's strategy steps, implemented by a Python scanner
        # script that JMAK (the AI) writes.  Here a stand-in for JMAK writes the
        # script so the whole offline chain can be checked without an LLM.
        assert not hasattr(tradersbot, "PRESETS"), "a fixed rule set is still in the bot"
        assert not hasattr(tradersbot, "compiled_rules"), "a rule compiler is still in the bot"
        import importlib.util as _ilu
        assert _ilu.find_spec("botsignal") is None, "the strategy compiler is still there"
        _ok, _st = strategy.save_strategy({"name": "selftest strategy", "steps": [
            {"text": "EMA20 is above EMA50"},
            {"text": "a bullish Fair Value Gap in the last 12 candles"},
            {"text": "the last closed candle is bullish"},
        ]})
        assert _ok, _st
        # 1. the request JMAK receives carries the user's exact steps + the contract
        _msg, _mst = tradersbot.build_request(_st["id"])
        assert _mst and "EMA20 is above EMA50" in _msg and "def scan(candles, ctx)" in _msg
        assert botscript.script_path(_st["id"]) in _msg, "the prompt has no path to write to"
        # 2. before JMAK has written the script the bot refuses to scan
        _cfg = tradersbot.normalise({"strategy_id": _st["id"], "min_confidence": 0,
                                     "min_rr": 0})
        _no = tradersbot.scan(None, _cfg)
        assert _no["ok"] is False and "scanner script" in _no["errors"][0].lower(), _no
        # 3. a script that would use the network / an AI is rejected (offline rule)
        _bad = botscript.validate("import requests\nSCANNER_API = 1\n"
                                  "def scan(c, x):\n    return {}\n")
        assert not _bad["ok"] and any("offline" in e for e in _bad["errors"]), _bad
        # 4. JMAK writes the scanner script (written with write_file, like the agent does)
        _ai_script = """SCANNER_API = 1


def scan(candles, ctx):
    h = ctx["helpers"]
    closes = h["closes"](candles)
    if len(closes) < 60:
        return {"side": "", "steps": [], "notes": "not enough candles"}
    e20, e50 = h["ema"](closes, 20), h["ema"](closes, 50)
    step1 = e20[-1] > e50[-1]
    fvgs = [f for f in h["find_fvgs"](candles)
            if f["side"] == "BUY" and f["index"] >= len(candles) - 12 and not f["filled"]]
    step2 = bool(fvgs)
    last = candles[-1]
    step3 = float(last["close"]) > float(last["open"])
    steps = [
        {"name": "EMA20 is above EMA50", "ok": step1,
         "detail": "EMA20 %.5f vs EMA50 %.5f" % (e20[-1], e50[-1])},
        {"name": "a bullish Fair Value Gap in the last 12 candles", "ok": step2,
         "detail": "%d unfilled bullish FVG" % len(fvgs)},
        {"name": "the last closed candle is bullish", "ok": step3,
         "detail": "close %.5f vs open %.5f" % (float(last["close"]), float(last["open"]))},
    ]
    return {"side": "BUY" if all(x["ok"] for x in steps) else "",
            "confidence": 100 if all(x["ok"] for x in steps) else 0, "steps": steps}
"""

        def _fake_jmak(message, timeout):
            _p = botscript.script_path(_st["id"])
            os.makedirs(os.path.dirname(_p), exist_ok=True)
            with open(_p, "w", encoding="utf-8") as _fh:
                _fh.write(_ai_script)
            return True, "I implemented your three steps."

        _built = tradersbot.build_script(_fake_jmak, agent="selftest JMAK",
                                         strategy_id=_st["id"])
        assert _built.get("ok"), _built
        assert tradersbot.script_status(_st["id"])["state"] == "ready"
        _sig = tradersbot.build_signal("EURUSD", "H1", _rows, _cfg)
        assert _sig and _sig["side"] == "BUY" and _sig["steps"], "the scanner script found no setup"
        assert _sig["strategy"] == "selftest strategy"
        assert _sig["steps"][0]["name"] == "EMA20 is above EMA50", "the checklist is not the user's steps"
        assert _sig["tp"] > _sig["entry"] > _sig["sl"]
        assert _sig["script_built_at"], "the signal does not say which script produced it"
        _sig["chart"] = tradersbot._signal_extras(_sig, tradersbot._slim_candles(_sig["candles"]))
        _png = tradersbot.chart_png(_sig)
        assert _png and _png[:4] == b"\x89PNG", "the signal chart did not render"
        tradersbot.add_drawing({"symbol": "EURUSD", "kind": "hline", "price": 1.1100,
                                "label": "selftest"})
        assert len(tradersbot.list_drawings("EURUSD")) == 1
        assert len(tradersbot.chart_png(_sig)) != len(_png), "the user drawing is not on the chart"
        assert "SIGNAL" in tradersbot.ai_message(_sig, _cfg)
        # 5. editing the strategy makes the script stale → the bot stops and asks again
        _ok, _st2 = strategy.save_strategy({"id": _st["id"], "name": "selftest strategy",
                                            "steps": [{"text": "EMA20 is above EMA50"},
                                                      {"text": "RSI(14) above 40"}]})
        assert _ok, _st2
        assert tradersbot.script_status(_st["id"])["state"] == "stale"
        _stale = tradersbot.scan(None, _cfg)
        assert _stale["ok"] is False and "changed" in _stale["errors"][0].lower(), _stale
        assert tradersbot.build_script(_fake_jmak, agent="selftest JMAK",
                                       strategy_id=_st["id"]).get("ok")
        assert tradersbot.script_status(_st["id"])["state"] == "ready"
        # and with no saved strategy the bot refuses to scan at all
        _saved = tradersbot.settings()
        _empty = tempfile.mkdtemp(prefix="jmak_nostrat_")
        _old3 = os.environ.get("JMAK_HOME")
        os.environ["JMAK_HOME"] = _empty
        try:
            _r = tradersbot.scan(None, tradersbot.normalise({"symbols": ["EURUSD"]}))
            assert _r["ok"] is False and "No strategy to run" in _r["errors"][0]
        finally:
            os.environ["JMAK_HOME"] = _old3
            shutil.rmtree(_empty, ignore_errors=True)
        tradersbot.save_settings(_saved)
        print(f"    offline engine: JMAK wrote the scanner script ({_built.get('steps')} steps "
              f"reported · validated · stored) → {_sig['side']} {_sig['symbol']} "
              f"({_sig['steps_passed']}/{_sig['steps_total']} checks) · R:R {_sig['rr']} · "
              f"chart {len(_png) // 1024}KB · stale script refused after an edit · "
              f"no AI and no tokens at scan time")

        # ── profiles ───────────────────────────────────────────────────────
        assert profiles.ensure_default()["profiles"]
        assert profiles.create("selftest user")["ok"]
        assert len(profiles.list_profiles()) == 2
        assert profiles.backup()["ok"] and profiles.list_backups()
        assert profiles.delete(profiles.list_profiles()[1]["id"])["ok"]
        print(f"    profiles: create · switch · backup · restore · delete OK "
              f"({len(profiles.list_profiles())} profile(s) in the sandbox)")

        # ── self diagnosis & repair ────────────────────────────────────────
        _dg = selfrepair.diagnose({})
        assert _dg["ok"] and _dg["total"] >= 40
        with open(os.path.join(_tmp2, "desk.json"), "w") as _fh:
            _fh.write("{ not json at all")
        assert any(not c["ok"] for c in selfrepair.diagnose({})["checks"])
        _rep = selfrepair.repair({})
        assert _rep["ok"] and _rep["fixed"] >= 1, _rep
        json.load(open(os.path.join(_tmp2, "desk.json")))
        print(f"    self-repair: {_dg['score']}% healthy → found a corrupt file → "
              f"repaired it ({_rep['fixed']} fix) and kept a .broken copy")

        # ── the new UI is really in the served page ────────────────────────
        for _needle in ("function dismissModal", "Trading section", "Traders Bot",
                        "tbScriptHTML", "/api/tradersbot/build", "tbViewScript",
                        "Ask JMAK to build the scanner script",
                        "Risk &amp; Target", "body.light", 'id="hs-btn"',
                        'id="disc-btn"', "paintRiskTarget", "openProfiles",
                        "openSelfCheck", "tbShowChart"):
            assert _needle in WEB_HTML, f"the UI is missing: {_needle}"
        assert "Strategy Mode" not in WEB_HTML, "the old label is still in the UI"
        print("    UI: click-outside-to-close · Trading section · Traders Bot · "
              "Risk & Target (plain English) · Hard Stop · Disconnect · profiles · "
              "self-repair · light theme · responsive")
    finally:
        if _old2 is None: os.environ.pop("JMAK_HOME", None)
        else: os.environ["JMAK_HOME"] = _old2
        shutil.rmtree(_tmp2, ignore_errors=True)

    print(f"\n{BRAND} selftest complete.")
    return 0

def main():
    parser = argparse.ArgumentParser(description=f"{BRAND} — {TAGLINE}")
    parser.add_argument("--selftest", action="store_true")
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--agent", default="macOS Auto-Pilot")
    parser.add_argument("--input", default="")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-shortcut", action="store_true")
    parser.add_argument("--native", action="store_true",
                        help="open JMAK in its own native window (default)")
    parser.add_argument("--browser", action="store_true",
                        help="open JMAK in the default web browser instead of a native window")
    parser.add_argument("--no-native", action="store_true",
                        help="never open a native window (implies --browser)")
    parser.add_argument("--pair", nargs=2, metavar=("PORT", "CODE"))
    parser.add_argument("--connect", type=int, metavar="PORT")
    args = parser.parse_args()
    if args.selftest: return selftest()
    if args.pair or args.connect:
        print(f"[{BRAND}] --pair / --connect are Android-only (wireless ADB). "
              f"On macOS JMAK runs natively — nothing to pair.", file=sys.stderr)
        return 1
    print(f"\n{BRAND} v{VERSION}", file=sys.stderr)
    print(f"{TAGLINE}\n", file=sys.stderr)
    device = WindowsDevice()
    print(f"[{BRAND}] device: {device}", file=sys.stderr)
    if device.info.get("acc") != "granted": print_pairing_guide()
    bus = EventBus(); confirm = ConfirmationBroker(bus)
    plugins = PluginManager(); learnings = LearningStore()
    attachments = AttachmentStore(); mcp = MCPManager()
    agent = AgentManager(device, bus, confirm, plugins, learnings, attachments, mcp)
    confirm.auto_yes = bool(agent.settings.get("auto_confirm", False))
    schedules = ScheduleStore()
    scheduler = Scheduler(schedules, agent, bus)
    if args.headless:
        if not args.input:
            print("--headless requires --input", file=sys.stderr); return 1
        return headless(agent, confirm, args.agent, args.input)
    scheduler.start()
    # ── MetaTrader 5: install the MCP server if needed, find the terminal,
    #    connect — in the background so the UI is up immediately.  Then
    #    PREWARM every MCP server: spawning the MT5 one costs ~10 s on macOS
    #    (Wine + Windows python + terminal login) and that must happen now,
    #    at start-up — not on the first order.
    def _startup_mcp_warm():
        try:
            if mt5auto.load_config().get("auto", True):
                mt5auto.auto_setup(mcp, allow_install=True)
        except Exception as e:
            print(f"[{BRAND}] mt5 auto-setup: {e}", file=sys.stderr)
        try:
            rep = mcp.prewarm(timeout=240.0)
            for k, v in (rep or {}).items():
                print(f"[{BRAND}] mcp '{k}' warm=" + ("yes" if v.get("ok") else "no") +
                      f" in {v.get('seconds')}s"
                      + (f" ({v.get('tools')} tools)" if v.get("ok") else
                         f" — {v.get('error', '')[:120]}"), file=sys.stderr)
        except Exception as e:
            print(f"[{BRAND}] mcp prewarm: {e}", file=sys.stderr)

    try:
        threading.Thread(target=_startup_mcp_warm, daemon=True,
                         name="mt5-auto").start()
    except Exception as e:
        print(f"[{BRAND}] mt5 auto-setup: {e}", file=sys.stderr)
    web = WebServer(device, agent, bus, confirm, schedules, plugins,
                     learnings, attachments, mcp, args.port)
    web.scheduler = scheduler
    server = web.serve_forever()
    url = f"http://127.0.0.1:{web.port}/"
    print(f"[{BRAND}] UI: {url}", file=sys.stderr)
    print(f"[{BRAND}] plugins: {len(plugins.by_name)} · "
          f"learnings: {len(learnings.learnings)} · "
          f"attachments: {len(attachments.list())} · "
          f"MCP: {len(mcp.list())}", file=sys.stderr)
    print(f"[{BRAND}] default model: {agent.get_default_provider()}/{agent.get_default_model()}",
          file=sys.stderr)
    if not args.no_shortcut and not getattr(sys, "frozen", False):
        install_home_shortcut(__file__)

    # ── hold-to-talk: arm the global push-to-talk key ────────────────────
    try:
        web.ptt.start_services()
        _hk = web.ptt.state().get("hotkey", {})
        print(f"[{BRAND}] hold-to-talk key: {_hk.get('key_pretty', 'not set')} "
              f"({_hk.get('state', '?')})", file=sys.stderr)
    except Exception as e:
        print(f"[{BRAND}] hold-to-talk: {e}", file=sys.stderr)

    # ── how the UI is shown ──────────────────────────────────────────────
    # Default: JMAK gets its own native window (no browser tab).  The HTTP
    # server runs on a background thread so the window (and the hold-to-talk
    # API) stays responsive.  --browser / --no-native keep the old behaviour.
    native = (not args.browser) and (not args.no_native) and _webview_available()
    if native:
        srv_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2},
                                      name="jmak-http", daemon=True)
        srv_thread.start()
        print(f"[{BRAND}] native window — {url}", file=sys.stderr)
        try:
            rc = run_native_window(web, url)
        finally:
            print(f"[{BRAND}] window closed — shutting down...", file=sys.stderr)
            try: scheduler.stop()
            except Exception: pass
            try: server.shutdown()
            except Exception: pass
        return rc or 0

    if not args.no_browser: open_browser(url)
    print(f"[{BRAND}] Ctrl+C to stop\n", file=sys.stderr)
    try: server.serve_forever()
    except KeyboardInterrupt:
        print(f"\n[{BRAND}] shutting down...", file=sys.stderr)
        scheduler.stop(); server.shutdown()
    return 0

if __name__ == "__main__":
    sys.exit(main())