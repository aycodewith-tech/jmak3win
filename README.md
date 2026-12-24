# JMAK Windows Version— AI Agent that drives your Windows PC

A local AI agent that controls your Mac like a human would. It reads the screen,
clicks, types, launches apps, reads files, sends messages, runs shell commands —
and asks for confirmation before doing anything that can't be undone.

**macOS only.** This build runs natively on the Mac — there is no Termux, no
Android, no ADB, no root. Everything is done through macOS's own tools:
`osascript` / System Events, `cliclick`, `screencapture`, `say`, `pbcopy`,
`pmset`, `networksetup` and the Vision / Accessibility frameworks.

It is the macOS counterpart of JMAK 2.2 (Windows): the agent loop,
prompts, memory, providers, planning, subagents, the Trading section (formerly
*Strategy Mode*), the journal and the trading desk keep their behaviour — the
platform layer was rewritten for macOS, and **MetaTrader 5 is connected the
macOS way** (see [🔌 MT5 auto-setup](#-mt5-auto-setup) — MT5 lives inside a
Wine bottle on a Mac, so the MCP server runs there too).

### ⬆️ Upgraded build

This folder is the **upgraded** JMAK PRO. On top of everything above it adds
**🤖 Traders Bot** (an *offline* signal engine: **JMAK writes a Python scanner
script for your saved strategy**, then the bot runs that script with no AI and no API
tokens), signal **chart images** with your own drawings, one merged
plain-English **Risk & Target** section, **🛑 Hard Stop** and **⏻ Disconnect**,
**👤 user profiles** with backup & restore, **🩺 Self Diagnosis & Repair**, a
**☀ light theme**, a very responsive layout, and click-outside-to-close on
every pop-up. **No existing logic or computation was changed.**

→ Jump straight to **🆕 The 11 upgrades in this build**, further down this file.


## Installation

```bash
cd jmak-mac-2.3

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Optional but recommended (mouse + keyboard automation)
brew install cliclick

# Optional: Vision OCR + the AXUIElement accessibility tree (read_screen)
pip install pyobjc-framework-Vision pyobjc-framework-ApplicationServices
```

```
app.py        entry point, web UI, HTTP server, native window launcher
ptt.py        hold-to-talk: Apple Speech / Whisper capture + global hotkey
jmak_launcher.py  frozen (.app) entry point — logs to ~/Library/Logs/JMAK
JMAK.spec     PyInstaller recipe for dist/JMAK.app
brain.py      prompts, memory, providers, agent loop, subagents
tools.py      macOS tool implementations (MacDevice), plugins, MCP, storage
voice.py      speech-to-text, text-to-speech, voice-only summarising
strategy.py   the Trading section's strategy (step-gated playbooks) + the journal
desk.py       trading desk — signals, risk manager, profit target, RUN/STOP loop
tradersbot.py 🤖 Traders Bot — the OFFLINE signal engine, chart renderer, dashboard
botscript.py  the scanner-script harness — asks JMAK for the script, validates it,
              stores it, imports it and runs it (no rule engine, no compiler)
profiles.py   👤 user profiles, full backup & restore
selfrepair.py 🩺 self diagnosis & repair
mt5locate.py  finds MetaTrader 5 (macOS: .app bundle + Wine bottle + terminal64.exe)
mt5auto.py    installs / registers / connects the MT5 MCP server (macOS: wine launcher)
tests/        test_upgrades.py — 110 tests covering the upgrades + regressions
README.md     this file
```

Run it: `python3 app.py` and open <http://127.0.0.1:8791>.
Or double-click `run.command`.

---

## Requirements

- **macOS 12 or newer** (developed and tested on macOS 15.7).
- **Python 3.8+** (developed and tested on Python 3.11).
- **Xcode Command Line Tools** (`osascript`, `screencapture`, `say`, `pmset`,
  `networksetup`, `/bin/zsh` all ship with macOS).
- **`cliclick`** — mouse and keyboard automation (`brew install cliclick`).
  Without it the rest of the app works; `tap` / `swipe` / `scroll` / `type_text`
  say exactly that they need it.
- **pyobjc** (optional) — Vision OCR for `read_screen` and the AXUIElement
  accessibility tree. Without it `ui_dump` reports that pyobjc is missing.
- **MetaTrader 5 for macOS** (optional, for the trading side) — the
  `/Applications/MetaTrader 5.app` bundle.

### Permissions

macOS asks for two permissions the first time they are used — both are one-time
toggles in **System Settings → Privacy & Security**:

| Capability | How it works on macOS | Permission |
| --- | --- | --- |
| Mouse + keyboard | `cliclick` + System Events (`osascript`) | Accessibility |
| Accessibility tree | AXUIElement API (pyobjc) / System Events | Accessibility |
| Screenshots | `screencapture -x` | Screen Recording |
| OCR (`read_screen`) | Vision framework (pyobjc) | — |
| Notifications | `display notification` (osascript) | Notification |
| Speech (`tts_speak`) | `say` | — |
| Volume / Wi-Fi / power | `osascript`, `networksetup`, `pmset`, AppleScript | — |

The web UI shows a badge (`Ready ✓`). Click the device bar to see what is
available on this Mac.

---

## Running

```bash
python3 app.py                        # JMAK opens in its OWN native window (no browser tab)
python3 app.py --browser              # old behaviour: open in the default browser
python3 app.py --port 8791            # pick a port
python3 app.py --no-browser           # don't open a browser (implied by the native window)
python3 app.py --headless --input "list the files in ~/Downloads"
python3 app.py --selftest             # offline self-test, no API key needed
```

Flags: `--native` (default), `--browser`, `--no-native`, `--port`, `--no-browser`,
`--no-shortcut`, `--headless --agent <name> --input "..."`, `--selftest`.

### The native macOS app (`.app`)

`dist/JMAK.app` is a double-clickable app bundle built with
PyInstaller — **no terminal window, no browser tab**: JMAK gets its own window
(pywebview / WKWebView) and a Dock icon.

```bash
pyinstaller --noconfirm --clean JMAK.spec     # rebuild dist/JMAK.app
open "dist/JMAK.app"                 # run it
```

The bundle carries the TCC usage strings it needs (microphone, speech
recognition, Apple Events).  The first time you use push-to-talk macOS asks for
**Speech Recognition** (+ Microphone); the first time you use the global
push-to-talk key it asks for **Accessibility** — System Settings → Privacy &
Security → Accessibility → switch **JMAK** on.  The app notices the
permission the moment you grant it, no restart needed.

Logs: `~/Library/Logs/JMAK/jmak.log`.

---

## 🎙 Hold-to-talk (push-to-talk)

Press and hold the **🎙 Hold to talk** button in the message bar (or the
push-to-talk key), speak, and let go — the microphone closes on release and
your sentence becomes text.

| Setting (Settings → 🎙 Hold-to-talk) | What it does |
| --- | --- |
| **Hold-to-talk button** | shows/hides the 🎙 button in the message bar |
| **Send the message automatically when I release the button** | **on** → the transcript is sent to the agent the instant you let go. **off** → the transcript is dropped into the message box so you can edit it before pressing Send |
| **Push-to-talk key** | any key or combo — `Option+F8` (default), `Ctrl+Shift+Space`, `F13`, `⌘+D` … Press **🎯 Set key** and hit the combination. It is a *system-wide* key: it works while you are in any other app, and it is not swallowed, so it still types normally elsewhere. **✕ Clear** removes it |

How it works

* **Native window** → the recording is done by `ptt.py` with **Apple Speech**
  (`AVAudioEngine` + `SFSpeechRecognizer`, on-device) — streaming partial text
  appears in the message box while you speak.  If Apple Speech is unavailable
  and an OpenAI/Groq key is configured, it falls back to **Whisper**
  (`/audio/transcriptions`).  (A `WKWebView` cannot use the Web Speech API — its
  `webkitSpeechRecognition` never starts and `getUserMedia` never resolves —
  which is why the microphone is handled natively.)
* **Browser tab** (`--browser`) → the page uses the browser's own
  `SpeechRecognition`, exactly like before.
* **The global key** is a raw **Quartz event tap** (`CGEventTapCreate`,
  listen-only) matching the virtual key code + exact modifier flags; `pynput`
  is the fallback when Quartz is unavailable.
* State lives in `ptt.py`; the UI both polls `/api/ptt/state` and receives
  pushes, so a hold started from another app still updates the window
  instantly.

Endpoints: `GET /api/ptt/state`, `POST /api/ptt/down`, `POST /api/ptt/up`,
`POST /api/ptt/cancel`.

---

## What it can do on macOS

| Area | Tools | macOS implementation |
| --- | --- | --- |
| Shell | `shell` | `/bin/zsh -lc` (your PATH applies) |
| Screen | `screenshot`, `see_screen`, `read_screen`, `screen_size` | `screencapture` + Vision OCR (pyobjc) |
| Screen tree | `ui_dump`, `find_element`, `click_text`, `click_element`, `wait_for_element` | AXUIElement tree of the front-most app (pyobjc) |
| Input | `tap`, `swipe`, `scroll`, `long_press`, `type_text`, `press_key` | `cliclick` + System Events (unicode via clipboard paste, `cmd+c` combos supported) |
| Apps | `launch_app`, `list_apps`, `force_stop`, `install_app`, `uninstall_app`, `clear_app_data` | `open -a`, `/Applications` scan, AppleScript quit + `pkill`, Trash, `~/Library` |
| Files | `list_dir`, `read_file`, `write_file`, `search_files` | Python + glob |
| Comms | `send_sms`, `send_whatsapp`, `send_email`, `call_number`, `share_text` | `sms:` / `https://wa.me/` / `mailto:` / `tel:` deep links, clipboard |
| System | `volume_set`, `brightness_get`, `brightness_set`, `wifi_toggle`, `reboot`, `lock_screen`, `wake_screen` | `osascript`, `networksetup`, `pmset`, `caffeinate`, System Events |
| Clipboard | `clipboard_get`, `clipboard_set` | `pbpaste` / `pbcopy` |
| Notify | `notify`, `toast` | `display notification` (osascript) |
| Speech | `tts_speak` | `say` |
| Info | `device_info`, `battery_status`, `wifi_status` | `sw_vers`, `sysctl`, `pmset -g batt`, `shutil.disk_usage`, `networksetup` |

### Tools that are NOT available on macOS (honest no-ops)

These existed in the Windows/Android builds and have no macOS equivalent;
calling them returns a clear message instead of pretending:

`unlock_screen` (macOS will not let a script type the password at the login
window), `vibrate` (no vibration hardware), and the Android-only ADB/root
endpoints (`/api/pair`, `/api/connect` now return an explanatory error).
`brightness_get` / `brightness_set` need the `brightness` CLI — macOS exposes no
public brightness API, so without it they say so.

---

## Features

- **AI BRAIN IMPROVEMENTS** — learns successful tool sequences and reuses them.
- **File attachments** — attach files; the agent can read or view them.
- **Plugins / MCP** — import, edit, delete plugins; add MCP servers; a README
  icon in the Plugins tab explains how to build plugins.
- **Subagents** — in long-term mode the agent can spawn subagents with their own
  context windows (sequentially or in parallel).
- **Adaptive thinking & effort controls** — auto / low / medium / high.
- **Interactive visualizations & app connectors** — charts, mermaid diagrams,
  inline HTML widgets, built-in mini-apps.
- **Continue button** — resume a run that was cut off.
- **Voice** — speech-to-text (browser Web Speech API, or Apple Speech in the
  native window), text-to-speech, language picker, and voice-only summarising
  of long replies.
- **🎙 Hold-to-talk** — press & hold (button or a global key that works from
  any app), release to finish; optional auto-send on release; editable key
  mapping (see the section above).
- **Round limits** — normal and long-term max rounds in Settings.
- **🎯 Trading section** *(was Strategy Mode)* — your own ordered playbook the
  agent must follow step by step, with evidence; no step can be skipped.
- **🤖 Traders Bot** — offline signal scanner · scanner + entry · scanner + AI
  trade management. No AI and no API tokens for the scanning.
- **📈 Signal charts** — a rendered entry chart for every signal, with your own
  levels, zones and trend lines drawn on it.
- **🛡 Risk & Target** — one plain-English section for the money rules.
- **🛑 Hard Stop** and **⏻ Disconnect** — stop everything / close the port and
  the app.
- **👤 User profiles** — several users on one Mac, with backup and restore.
- **🩺 Self Diagnosis & Repair** — JMAK checks itself and fixes what it can.
- **☀ Light theme** — plus a fully responsive layout.
- **📓 Journal** — every strategy step, run outcome and note, recorded
  automatically and readable in the Journal panel.

---

## 🎯 Trading section — Strategy Mode + 📓 Journal  *(ported from JMAK 2.4)*

> **Renamed.** This feature is called the **Trading section** in the UI now (upgrade 2).
> The behaviour below is unchanged — only the label moved.

The trading app's **Strategy Mode** is a *step-gated playbook*: the desk only
acts when every step of the user's plan is satisfied, in order. That is now
the PC agent's strategy feature.

**A strategy is an ordered list of steps you write.** Each step has

| field | meaning |
| --- | --- |
| **text** | what must be done — e.g. *"Create the folder Reports on the Desktop"* |
| **done when** | optional — the proof that the step is really finished |
| **enabled** | switch a step off without deleting it |

Open **🎯** in the header to build one: **＋ Add step**, edit any step,
**↑ / ↓** to reorder, **✕ delete**, then **💾 Save strategy** and
**▶ Activate this strategy**. One strategy is active at a time.

### While a strategy is ACTIVE — the hard gate

1. The steps are injected into the system prompt as an **ordered plan**, and
   the agent is told it is a hard gate, not a suggestion.
2. The agent is given three extra tools: `strategy_status`,
   `strategy_step_done(step_id, evidence)`, `strategy_step_fail(step_id, reason)`.
3. **Step N cannot be completed before step N-1.** `strategy_step_done(2, …)`
   while step 1 is pending is *refused* — exactly like a skipped step in the
   trading playbook.
4. **Evidence is required — and it must be REAL.** Marking a step done with no
   evidence is refused, and so is evidence that does not quote a *successful*
   tool output from this run (the loop records every `ok=True` tool result;
   errors are never recorded, because quoting a failure proves nothing). So if
   a step cannot be done, the only honest option left to the agent is
   `strategy_step_fail`.
5. **The run cannot finish early.** `task_complete` — and a text-only final
   answer — is rejected with a `STRATEGY GATE` message naming the next step,
   whatever the supervisor switches say.
6. A step that **fails** blocks the strategy: the run ends **INCOMPLETE**
   and says which step failed and why. It can be retried and proved later.
7. Pressing **Continue** resumes the same run where it stopped; a new task
   starts the strategy again from step 1.

With **no strategy active** none of this happens: `begin_run()` returns
`None`, no extra tools, no prompt block, no gate — the agent behaves exactly
as it did before this feature existed.

### 📓 Journal

Every transition is appended to `~/.jmak/journal.jsonl` as one JSON object per
line — the same idea as the per-mode journal in the trading app:

```
strategy_saved / strategy_activated / run_started /
step_done / step_failed / run_completed / run_incomplete /
task_completed / task_incomplete / note
```

Open **📓** in the header to read it, filter it (**All · Runs · Steps ·
Notes · Strategy**), add a note, or clear it. The agent can write to it too
(`journal_note` / `journal_read`).

### HTTP API (used by the UI)

| method | path | body | does |
| --- | --- | --- | --- |
| GET | `/api/strategies` | — | strategies, active id, last run, strategy journal |
| POST | `/api/strategies/save` | `{id?, name, description, steps:[{text, done_when, enabled}]}` | create / update |
| POST | `/api/strategies/activate` | `{id}` (`""` = deactivate) | activate / deactivate |
| POST | `/api/strategies/delete` | `{id}` | delete |
| GET | `/api/journal?limit=&kind=` | — | journal entries, newest first |
| POST | `/api/journal/add` | `{text}` | add a note |
| POST | `/api/journal/clear` | — | truncate the journal |

### Tests

```bash
python3 tests/test_strategy.py
```

52 tests — the store, the step gate (a skip is refused, evidence is
required and must quote a real tool output, a failed step blocks completion),
the journal, the brain wiring,
a scripted agentic loop where a model that tries to call `task_complete`
early is pushed back, and the HTTP endpoints. `python app.py --selftest`
also checks the gate (section `[14]`).

---

## 📡 Trading desk — signal terminal · risk manager · profit target  *(2.2.0)*

Inside the 🎯 **Trading section** there are now four tabs: **📋 Steps ·
🛡 Risk & Target · 📡 Signal terminal · 🔌 MT5**.

> *Risk* and *Target & Run* used to be two tabs. They are **one section** now,
> written in plain English — see section **5** further down.

### 📡 Signal terminal

Every trade the agent takes is posted **the moment MetaTrader answers** —
entry, lots, SL, TP, R:R and the ticket number. Refused orders appear in red
with the reason. Signals live in `.jmak\signals.jsonl` (append-only) and are
copied into the journal (`signal_posted` / `signal_rejected`).

| what the agent did | what the terminal shows |
| --- | --- |
| `mcp_place_market_order` | `🟢 BUY EURUSD 0.01 lot @1.0682 #880001` |
| `mcp_modify_position` | `🛠 modify #880001 SL 1.06286 TP 1.07888` |
| `mcp_close_position` | `⛔ close #880001` |
| the gate refused it | `🔴 BUY EURUSD 0.01 lot — RISK BLOCK — …` |

### 🛡 Risk manager — enforced, not advice

`desk.check_order()` runs **before** an MT5 order tool can reach the server.
An opening order that breaks a limit is refused and the refusal names the
rule (and, for size, the correct lot). Modifying a stop or closing a position
is **never** blocked — that is how risk is reduced.

| setting | what it enforces |
| --- | --- |
| Entry mode / Entry offset % | `market` at price, or a `limit` about N% away |
| Stop loss % / Take profit % | SL and TP distance from the entry price |
| Risk per trade % | (entry − stop) × lot × contract value ≤ this % of equity; a bigger lot is refused with the right size |
| Min R:R | reward : risk |
| Max open trades | read from the live `get_all_positions` |
| Max trades / day · / hour | counted from the signal ledger |
| Cooldown (min) | after a trade |
| Daily loss stop % · Max drawdown % | from the day's start equity / the equity peak |
| Max lot | hard lot cap |
| Require SL / Require TP | a pending order must carry both |

`mcp_place_market_order()` has no stop-loss argument, so the prompt makes the
model call `mcp_modify_position` immediately after — and that call is what the
signal terminal shows next.

### 🎯 Profit target + RUN NOW / STOP

Set a target (% of equity or a cash amount), an optional trade cap (0 = none)
and an optional loss cap. **▶ RUN NOW** hands the *active strategy* to the
agent, waits for that run to finish, re-reads the account and fires the next
run — trade after trade — until:

* the profit target is reached (`TARGET REACHED +5.02%`),
* the loss cap, daily-loss stop or drawdown stop fires,
* the trade cap is reached, or
* **■ STOP** is pressed (stops the loop *and* cancels the run in flight).

With no cap it keeps going until you stop it. The message sent each round is
`desk.run_message()` — the strategy steps in order, the risk numbers and
"place exactly ONE trade, or none if the steps are not aligned".

### 🔌 MT5 auto-setup — the macOS way

MetaTrader 5 on a Mac is **not** a native program: `/Applications/MetaTrader 5.app`
is a Wine-wrapped bundle, and the PyPI `MetaTrader5` package it needs **ships
win_amd64 wheels only** — macOS Python cannot even import it. So on macOS the
MCP server has to run with the *Windows* CPython that lives inside the same
Wine bottle, and `--path` must be the **`C:\…` path inside that bottle**, not
the host path under `~/Library/Application Support`.

On start-up (background thread) JMAK:

1. **finds MetaTrader 5** — `/Applications/MetaTrader 5.app` (and
   `~/Applications`, broker-named bundles, Spotlight as a fallback), the Wine
   bottle (`net.metaquotes.wine.metatrader5`,
   `MetaTrader 5/Bottles/metatrader5`, `~/.wine`), and `terminal64.exe` /
   `terminal.exe` inside `drive_c` (any folder name, bounded walk), then derives
   the `C:\…` path (`mt5locate.py` → `mcp_terminal()`);
2. **installs the MCP server** — checks whether `metatrader_mcp` is importable by
   the Windows python in the bottle and runs
   `wine python -m pip install metatrader-mcp-server` there when it is missing;
3. **registers it** in `~/.jmak/mcp_servers.json` as `metatrader`, pointing at a
   launcher JMAK writes itself:
   `~/.jmak/mcp/metatrader-mcp/run-metatrader-mcp.sh` (0755) — the wine loader
   shipped inside the bundle + the Windows python + `--path C:\…\terminal64.exe`;
   credentials go in `credentials.env` next to it (0600) and are shell-quoted.
   A hand-written wrapper someone else registered is never clobbered;
4. **connects** — calls `get_account_info`; if the terminal is not running it
   launches `MetaTrader 5.app` and retries;
5. **prewarms** — spawning that server costs ~10 s (Wine + Windows Python + the
   terminal login) while every call after that is **8–25 ms**. The prewarm runs
   at start-up (and `RUN NOW` re-warms if the process ever died), so the first
   order of a session never pays the cold start. `tools/list` is cached for 30 s
   and one spawn lock prevents two threads starting two servers.

The 🔌 MT5 panel shows the state (`connected` / `needs_login` / `no_terminal` /
`install_failed`), the equity and the terminal path, and takes the login /
password / server once — saved to `~/.jmak/mt5.json` (0600).

Measured on this Mac (macOS 15.7, MetaTrader 5.app, Deriv demo):

| | time |
| --- | --- |
| cold start (wine → `initialize`) | 10.8 s |
| `tools/call get_account_info` after prewarm | 8–25 ms |
| `GET /api/desk` (2 real MT5 calls) after start-up | 28–44 ms |

### HTTP API — desk

| method | path | body | does |
| --- | --- | --- | --- |
| GET | `/api/desk` | — | risk, target, loop state, signals, stats, account |
| POST | `/api/desk/risk` | risk fields | save the risk profile (clamped) |
| POST | `/api/desk/target` | target fields | save the profit target |
| POST | `/api/desk/run` | `{}` | **RUN NOW** — start the loop |
| POST | `/api/desk/stop` | `{}` | **STOP** — stop the loop, cancel the run |
| POST | `/api/desk/signals/clear` | `{}` | clear the terminal |
| GET | `/api/mt5` | — | MT5 auto-setup report |
| POST | `/api/mt5/save` | `{login, password?, server, terminal_path?}` | save the MT5 account |
| POST | `/api/mt5/connect` | `{force?}` | detect + register + connect now |

### Tests

```bash
python3 tests/test_desk.py          # 74 tests
python3 tests/test_mt5locate.py     # 24 tests
python3 tests/test_mt5auto.py       # 43 tests
python3 tests/test_macos.py         # 30 tests — macOS device + Wine MT5 + prewarm
python3 -m unittest discover -s tests   # everything: 223 tests
```

`selftest` section `[15]` covers the desk too. A note on the MCP layer:
`MCPManager.call_tool` now asks the server that **declares** the tool first —
before this, a browser MCP answering "browser already in use" masked every
`mcp_get_account_info` / `mcp_place_market_order` call.

---

## 🆕 The 11 upgrades in this build

This build is a **drop-in upgrade** of JMAK PRO. Nothing that already traded,
scored, sized or decided was changed — the new features were only *added*
(and the maths was verified byte-for-byte against the previous folder — see
**✅ Tests for the upgrades** at the end).

| # | Upgrade | Where to find it |
| --- | --- | --- |
| 1 | **Click outside any pop-up to close it** | every pop-up and panel |
| 2 | **"Strategy Mode" is now the "Trading section"** | sidebar → 🎯 Trading section |
| 3 | **New 🤖 Traders Bot mode** with 3 offline sub-modes | sidebar → 🤖 Traders Bot |
| 4 | **Signal chart image** per signal, with your own drawings | Traders Bot → 📈 View chart |
| 5 | **Risk and Target & Run are ONE plain-English section** | Trading section → 🛡 Risk & Target |
| 6 | **🛑 Hard Stop** + **⏻ Disconnect** | header, Traders Bot dashboard |
| 7 | **👤 User profiles** — multiple users, backup & restore | sidebar → 👤 Profiles |
| 8 | **🩺 Self Diagnosis & Repair** | sidebar → 🩺 Self Diagnosis |
| 9 | **Very responsive layout + ☀ Light theme** | header → ☀ Light |
| 10 | **No logic or computation was changed** | verified by tests |
| 11 | **This README** | — |

---

## 1 · ✋ Click outside a pop-up to close it

Every pop-up in JMAK — Settings, Chat, Trader's Bot, Profiles, Self Diagnosis,
the Signal chart, the confirmation dialogs, the connection panel — now closes
when you click **anywhere outside the box**. You no longer have to hunt for the
✕ or the *Close* button.

* A click **inside** the dialog does nothing (so you can still select text).
* A drag that *starts* inside the dialog and ends outside does **not** close it
  — the outside click only counts if the press *began* on the dim background.
* **Esc** closes the top pop-up too.
* A **confirmation the agent is waiting for** is *answered*, never just
  dismissed: clicking outside means **Cancel / Skip**, so the agent never hangs.

> Implementation: `dismissModal(bg)` + a capture-phase `mousedown`/`click`
> listener in `app.py`. Every pop-up is a `.modal-bg` element, so one handler
> covers all of them.

---

## 2 · 🎯 "Strategy Mode" is now the **Trading section**

The feature is unchanged — only its name. Everything you traded with lives in
one place now:

```
🎯 Trading section
├── 📋 Steps            your ordered playbook (the hard gate)
├── 🛡 Risk & Target    one merged, plain-English money section  (upgrade 5)
├── 📡 Signal terminal  every trade the agent takes
└── 🔌 MT5              the MetaTrader 5 connection
```

The sidebar button, the window title and the tool messages the agent prints
all say **Trading section** now.

---

## 3 · 🤖 Traders Bot — the offline signal engine

A brand-new mode, in the sidebar. It has **three sub-modes**, and all three are
**offline**: the scanning is done by a small Python scanner script that **JMAK
(the AI) writes for your strategy** and the bot then runs
(`tradersbot.py` + `botscript.py`) — **no AI, no API tokens, no internet at
scan time**. The only thing it talks to is **MetaTrader 5**, either

* through the **MetaTrader 5 MCP server** JMAK already registers, or
* a **local MetaTrader 5 connection** (`import MetaTrader5`, if that Python
  package is installed on the machine).

### Mode 1 — 🔍 Offline Signal Scanner

> *"Find the signals. Do not trade."*

JMAK scans your watchlist with **the scanner script JMAK wrote for the strategy
you saved in the Trading section** (the bot has no rules of its own), and puts
every confirmed signal on a dashboard with its **step-by-step confirmation
list**. **No order is ever placed in this mode** — this is verified by a test.

### Mode 2 — ▶ Offline Scanner + Entry

> *"Find the signals and take the trade."*

The same scanner, but a signal where **every** check passes is executed on
MetaTrader 5:

* the **lot size** comes from your Risk & Target rules (`desk.position_size`),
* the **stop loss / take profit** come from the same rules (`desk.sl_tp_for`),
* the **risk gate** (`desk.check_order`) is asked first — an order that breaks
  a rule is **refused before it reaches MetaTrader** and is shown in red with
  the reason,
* the fill is posted to the Signal terminal too, exactly like an agent trade,
* the stop loss and take profit are attached with `modify_position` right after
  the fill.

Tick **Auto-execute** to let it do this while auto-scan is running.

### Mode 3 — 🤖 Offline Scanner + AI Entry / Trade Management

> *"Find the signals, then hand them to JMAK — the AI trades and manages them."*

The offline scanner does the cheap part (finding + confirming the signal, no
tokens spent). The finished signal is then sent to the **JMAK agent** with a
full brief: symbol, side, timeframes, scanner price, entry, stop, target,
reward:risk, confidence, **every scanner check**, and the risk rules it must
obey.

JMAK then

1. re-checks the live market,
2. enters the trade and attaches the stop loss / take profit,
3. **monitors and manages** the trade like a professional trader — moves the
   stop to break-even, trails it, closes early when the reason for the trade is
   gone,
4. reports back in plain English.

**You can talk to JMAK at any time** from the **💬 Ask JMAK** tab — about the
trade it is managing, about a signal it is watching, or about any trade you
have in mind. You can also tell it to *take* a trade or to *manage* a current
one:

> “what is happening on EURUSD right now?”
> “take the trade on the XAUUSD signal and manage it”
> “move the stop loss of my open trade to break-even”
> “close my open trade — the reason for it is gone”

Auto-scan, manual **🔍 Scan now**, and direct chat all work in this mode.

### The three sub-modes at a glance

| | Mode 1 Scanner | Mode 2 Scanner + Entry | Mode 3 Scanner + AI |
| --- | --- | --- | --- |
| Uses AI / tokens | ❌ no | ❌ no | ✅ yes (the agent part) |
| Finds signals | ✅ | ✅ | ✅ |
| Places the order | ❌ never | ✅ | ✅ (JMAK decides) |
| Manages the trade | ❌ | ❌ | ✅ JMAK manages it |
| Chat with JMAK | ❌ | ❌ | ✅ |

### Where the rules come from — JMAK writes the scanner script for YOUR strategy

The Traders Bot owns **no built-in signal rule** and **no rule compiler**. It
does not read your strategy either. The rules come from **you** — the strategy
you wrote in the **Trading section** — and it is **JMAK (the AI agent)** who
turns that strategy into a working scanner:

```
   you save a strategy  ──►  JMAK is asked to write a scanner script
        (Trading section)          (one AI request, with your steps word for word)
                                            │
                                            ▼
                              bot_scanners/<strategy>.py     ← plain Python, validated
                                            │
                                            ▼
   every scan after that:  the bot imports that file and calls scan(candles, ctx)
                           — no AI, no API tokens, MetaTrader 5 data only
```

**Step by step**

1. You write your strategy in the **Trading section** (one condition per step,
   in ordinary English) and press **Save**.
2. JMAK is asked — automatically, in the background, or on demand with
   **🤖 Ask JMAK to build the scanner script** — to write a small Python script
   that implements **exactly those steps**. The request carries your strategy
   word for word, the path to write to, and the contract the script must honour.
3. JMAK writes the script (with its `write_file` tool — or, if it prefers, it
   pastes the script into its reply and JMAK saves that). The script is then
   **validated**, stored in `~/.jmak/bot_scanners/<strategy>.py`, and its
   summary is saved in `~/.jmak/bot_scanners/index.json`.
4. **From then on the bot simply runs that script.** It imports the file and
   calls `scan(candles, ctx)` once per symbol per scan. Nothing else — no AI,
   no API token, no internet — is involved in scanning.

So the AI is used **once, when the script is written**. Everything after that
is offline.

#### What the script must look like

```python
SCANNER_API = 1

def scan(candles, ctx):
    """
    candles : list of dicts, OLDEST FIRST (the newest is candles[-1])
              keys: time, open, high, low, close, volume
    ctx     : {"symbol", "timeframe", "config", "helpers"}
    return  : {"side": "BUY" | "SELL" | "",
               "confidence": 0-100,                       # optional
               "steps": [{"name": "...", "ok": True/False, "detail": "..."}, ...],
               "notes": "..."}
    """
```

`ctx["helpers"]` hands the script ready-made maths so it does not have to
re-invent it: `ema(values, n)`, `sma(values, n)`, `rsi(values, n=14)`,
`atr(candles, n=14)`, `swing_points(candles)`, `find_fvgs(candles)` and
`closes(candles)`. It may of course write its own arithmetic instead.

The **`steps`** list is the checklist you see on the dashboard: **one entry per
step of your strategy, in your own words**, each with `ok` (did that step pass
on this chart) and `detail` (what the chart actually showed).

#### What is checked before a script is ever used

The script is validated the moment JMAK writes it:

| check | what it means |
| --- | --- |
| it parses | no syntax errors |
| it imports cleanly | no exception while loading |
| it has `scan(candles, ctx)` | the contract above |
| the return shape is right | `side` is BUY / SELL / empty, `steps` is a list of `{name, ok, detail}` objects |
| **the smoke test** | `scan()` is called on 240 synthetic candles — it must run, twice, and give the same answer both times (deterministic) |
| **it is offline** | `socket`, `ssl`, `requests`, `urllib`, `http`, `httpx`, `aiohttp`, `websocket`, `ftplib`, `smtplib`, `subprocess` → **rejected** |
| **no AI inside** | `openai`, `anthropic`, `google`, `groq`, `litellm`, `ollama`, `transformers` → **rejected** |
| **no MetaTrader access** | `MetaTrader5` / `mt5` → **rejected** (JMAK hands the script the candles) |

If the script fails a check, **JMAK is asked again, once**, with the exact
reason (so it can fix it), and the script is **never stored or run** until it
passes. A rejected attempt is shown in the Traders Bot settings with the
reason, and — if a working script was already in place — the working script is
**kept**.

#### Three rules keep the bot honest

* **No strategy → no signals.** With nothing saved the bot replies *“No
  strategy to run. The Traders Bot has no built-in rules of its own …”* and
  refuses to scan.
* **No script → no signals.** Until JMAK has written the scanner for your
  strategy the bot replies *“No scanner script yet. The Traders Bot has no
  rules of its own and no built-in strategy compiler — JMAK must write the
  scanner for your strategy first …”* and refuses to scan. There is a test
  that asserts both.
* **You edit the strategy → the script is stale.** The script remembers the
  fingerprint of the strategy it was written for. Change one character of a
  step and the bot stops, says *“Your strategy changed after JMAK built the
  scanner script …”* and waits for JMAK to write a new one. An old script can
  never keep trading a strategy you no longer use.

Change the strategy → JMAK writes a new scanner → the signals change. That is
verified end to end: save a different strategy, ask JMAK again, scan the same
candles, get different signals.

#### In the app

Traders Bot → **🎛 Strategy & scan settings** shows a panel for the strategy
you picked:

| what you see | what it means |
| --- | --- |
| **No strategy yet** | nothing saved in the Trading section — there is nothing for JMAK to build |
| **No scanner script yet** | JMAK has not written the scanner for this strategy — press **🤖 Ask JMAK to build the scanner script** |
| **JMAK's scanner script is ready** | the script is stored and is what the bot runs — with when it was written, by which agent, its size, and how many of your steps it reported |
| **The scanner script is out of date** | you edited the strategy — ask JMAK to rebuild it |
| **The scanner script was rejected** | JMAK's last attempt failed validation — the exact reasons are listed |

Buttons: **🤖 Ask JMAK to build the scanner script** (asks again — rebuilds
after an edit), **📄 View the script** (shows the whole file JMAK wrote, with
the modal's click-outside / Esc to close) and **🗑 Forget it**.

### The signal dashboard

Every signal card shows: symbol, side, timeframe, the strategy it came from
(and how many of its steps JMAK's scanner script reported), the
**entry / stop loss / take profit**, **reward:risk**, **confidence**, the live
price, a progress bar, and the **step-by-step confirmation list** — each line
ticked ✔ or crossed ✘ with the reason in plain English, e.g.

```
✔ EMA20 is above EMA50      — EMA20 above EMA50 and price above EMA20
✔ a bullish Fair Value Gap   — BUY gap between 1.13702 and 1.13712
✘ price sweeps a swing low   — no swing point was swept in the last 6 candles
✔ Reward is big enough       — R:R 2.00 (minimum 1.5)
```

and the actions **📈 View chart**, **✏ Add drawing**, **▶ Enter this trade**
(mode 2/3) and **🤖 Hand to JMAK** (mode 3).

A card only becomes **✅ fully confirmed** (and therefore enterable) when
**every** check is green.

### Scan settings

| setting | what it does |
| --- | --- |
| Strategy to run | which of your saved strategies the bot hunts with — empty = the one that is **active** in the Trading section, otherwise the first saved one |
| JMAK's scanner script | the panel described above: **🤖 Ask JMAK to build the scanner script**, **📄 View the script**, **🗑 Forget it**, and the state (*ready* / *missing* / *stale* / *rejected*) |
| Chart timeframe | where the signal forms (M1…D1) |
| Confirmation timeframe | the lower timeframe that must agree (or *none*) |
| Symbols to scan | comma separated watchlist, e.g. `EURUSD, GBPUSD, XAUUSD` |
| Candles to read per symbol | 60–1000 |
| Minimum confidence (%) | 0–100 — the share of your own directional steps that must agree |
| Minimum reward : risk | a signal is dropped below this |
| Seconds between auto-scans | 5–3600 |
| Signals kept on the dashboard | 5–300 |
| Bars drawn on the chart | 30–300 |
| Use the Risk & Target numbers | take the stop/target from the Trading section (recommended) |
| Scan automatically | run the scanner in the background |

---

## 4 · 📈 Signal chart image — with your own drawings

Every signal has a **📈 View chart** button. It opens a rendered **image** of
that signal's entry chart, drawn by JMAK's own offline chart engine (Pillow —
no internet, no chart library, no browser):

* the **candlesticks**,
* the **ENTRY / STOP / TARGET** lines with their prices,
* the **Fair Value Gap** the scanner found (shaded),
* the **swing points** it used,
* your own **drawings** on top.

The candles are stored *with* the signal, so the chart still opens after
MetaTrader is disconnected.

### Your drawings

Press **✏ Add drawing** on any signal (or on the dashboard) and add:

| kind | what it is |
| --- | --- |
| **Horizontal level** | one price — a dashed line with your label |
| **Zone / box** | two prices — a shaded rectangle (supply / demand) |
| **Trend line** | two prices — a straight line across the chart |

Give it a **label** and a **colour** (amber, blue, red, green or purple).
Drawings are saved **per symbol**, they are listed under the dashboard, and
they are painted on **every** chart of that symbol from then on — including
signals that arrive later.

---

## 5 · 🛡 Risk & Target — one section, written in plain English

**Risk** and **Target & Run** used to be two separate tabs. They are **one
tab now**, and every field is written the way you would explain it to someone
who has never traded:

| group | plain-English question |
| --- | --- |
| **1 · Risk** | *How much can you lose on ONE trade?* — money at risk (%), stop loss size (%), take profit size (%) |
| **2 · Which trades are good enough** | profit must be at least *N×* the risk · enter now or wait for a better price · must every trade have a stop loss / take profit |
| **3 · How many trades, and how often** | max open · max per day · max per hour · pause after a trade · biggest trade allowed |
| **4 · Emergency brakes** | stop for the day if I lose this much % · stop if my balance drops this much % from its best |
| **5 · Target** | *where do you want to get to?* — measure the goal in % or cash, the goal itself, stop after N trades, an emergency stop, how often to check, the pause between trades, and an optional note for JMAK |

Underneath there is a live sentence that explains the numbers you just typed:

> **In plain words:** on every trade you risk about **$10.00**. The trade
> closes itself if price goes 0.5% against you (your **stop loss**) or when it
> is 1% in your favour (your **take profit**) — that is **2.00×** your risk.
> Your goal is **+5% of my balance**, and JMAK keeps going until you press
> ■ STOP.

> **The numbers are the same numbers.** The field ids, the payloads and the
> two endpoints (`/api/desk/risk`, `/api/desk/target`) are unchanged — only the
> words around them changed, plus one **💾 Save Risk & Target** button that
> saves both halves at once. The old `risk` / `target` tab names still work if
> anything calls them.

---

## 6 · 🛑 Hard Stop and ⏻ Disconnect

Two buttons in the header, always within reach.

### 🛑 Hard Stop — force-stop JMAK *right now*

Whatever JMAK is doing, this stops it:

* the **agent run** (`cancel_current`),
* the **Trading section run loop** (`desk.stop`),
* the **Traders Bot scanner** and its auto-scan,
* every **AI trade job** in flight,
* every **pending confirmation** is answered *no* (so the agent cannot hang),
* the **hold-to-talk** microphone.

It never touches a trade that is already open on MetaTrader, and it never
changes a rule. `POST /api/hard_stop` returns exactly what it stopped:

```json
{"ok": true,
 "stopped": ["agent run", "Trading section run loop", "Traders Bot scanner",
             "hold-to-talk"],
 "summary": "stopped: agent run, Trading section run loop, Traders Bot scanner, hold-to-talk"}
```

### ⏻ Disconnect — close the port, then the app

`POST /api/disconnect`:

1. runs the Hard Stop,
2. stops the scheduler, the scanner and the push-to-talk engine,
3. **closes the HTTP port** JMAK is listening on (`server_close`),
4. closes the native window (when JMAK runs in its own window),
5. **closes the app**.

You get the usual confirmation prompt first, and the page shows *"⏻ JMAK
disconnected"*. Start JMAK again from the app / `run.command` whenever you
want it back.

---

## 7 · 👤 User profiles — multiple users, backup and restore

Sidebar → **👤 Profiles**. Each profile is a **complete JMAK user**:

* settings and API keys, chats and history, schedules and learnings,
* strategies, the **Trading section** (risk, target, signal terminal),
* the **Traders Bot** dashboard and its drawings,
* the MetaTrader 5 account, plugins, attachments.

### What you can do

| action | what happens |
| --- | --- |
| **＋ Create** | a new profile — empty, or a **copy** of the current one |
| **Use** | switch: the profile you leave is **saved first**, then the other user's data is loaded and the window reloads |
| **Rename** | change the display name |
| **💾 Backup** | writes a `.zip` into `~/.jmak/backups/` |
| **⤴ Restore** | puts a backup back — into the profile in use, or **as a new profile** |
| **🗑** | delete a profile (never the one you are using, never the last one) |

### Safety

* Switching profiles **snapshots the outgoing profile first** and **wipes the
  live data before loading the new one**, so a user never inherits another
  user's settings. A failed switch puts the old profile back.
* A restore **unpacks the archive to a staging folder first**. A damaged or
  empty zip is refused and **nothing is changed**.
* Backups are plain zip files with a `jmak-backup.json` manifest — you can
  keep them, move them to another Mac, or unpack them by hand.
* Only the last 40 backups are kept.

```
~/.jmak/profiles.json                 the registry + who is active
~/.jmak/profiles/<id>/…               one folder per profile
~/.jmak/backups/jmak-<name>-<ts>.zip   full backup archives
```

---

## 8 · 🩺 Self Diagnosis & Repair

Sidebar → **🩺 Self Diagnosis**. JMAK inspects itself (about **56 checks** in
**12 areas**), says in plain English what is wrong, and fixes what it can.

| area | what is checked |
| --- | --- |
| **Runtime** | Python version, interpreter |
| **Packages** | `requests` and `Pillow` (required) · pywebview, pyobjc Vision / ApplicationServices / Quartz / Cocoa / AVFoundation / Speech, pynput (optional) |
| **System tools** | `cliclick` `osascript` `screencapture` `say` `swiftc` |
| **Storage** | the `~/.jmak` folders exist, are writable, free disk space, leftover `.tmp` files |
| **Data files** | every JSON store parses **and** has the right shape |
| **Plugins** | every plugin compiles and loads |
| **Trading / Traders Bot** | the risk, target, signal, strategy and bot stores read back |
| **MCP** | MCP servers registered, MetaTrader 5 server registered, MT5 connection state |
| **AI** | default provider/model, whether a key is present |
| **App** | the web UI is really built |
| **Permissions** | the Accessibility permission |

You get a **health score** (0–100 %), the failing checks with the reason, and a
**🔧 Repair everything it can** button.

### What the repair does — all of it non-destructive

| fault | repair |
| --- | --- |
| missing folder | re-creates it |
| broken JSON file | **keeps the broken copy** as `<name>.broken-<timestamp>` and writes a fresh, valid one |
| plugin that will not compile | moves it to `plugins/_quarantine/` (never deletes it) |
| missing Python package | installs it with the very interpreter JMAK runs on (`pip install`) |
| missing `cliclick` | `brew install cliclick` (only when Homebrew is present) |
| leftover `*.tmp` file | removes it |
| unreadable trading / bot state | resets it to safe defaults |

Then it **re-diagnoses**, hot-reloads the plugins / MCP servers / settings, and
shows a **repair report**: *"3 fix(es) applied · health 89 % → 91 % · reloaded:
plugins, mcp servers · still needs a human hand: …"*.

---

## 9 · 🌗 Light theme + a very responsive layout

**☀ Light / 🌙 Dark** is a button in the header. Your choice is remembered in
`localStorage` **and** in `settings.json`, so it follows your profile.

The whole interface is now painted from **CSS variables** (surfaces, lines,
text, brand, status tints, shadows), so the light theme is complete: the
sidebar, the chat, the composer, every pop-up, the signal dashboard, the
charts, the toasts and the status chips all switch together.

**Responsiveness**

* breakpoints at **1100 px**, **860 px**, **520 px**, plus **600 px tall** and a
  **1600 px+** comfortable reading column,
* below 860 px the sidebar becomes a drawer and every pop-up becomes a
  **bottom sheet** (full width, rounded top),
* the Trading section and Traders Bot grids reflow (`auto-fit`),
* the signal grid tightens its cells, the action buttons stretch,
* `prefers-reduced-motion` turns the animations off.

---

## 10 · ✅ Nothing that was already there was changed

The trading maths was compared against the **previous folder**, value by
value:

`desk.sl_tp_for` · `desk.position_size` · `desk.unit_value` ·
`desk.check_order` · `desk.risk` · `desk.target` · `desk.signal_line`

All identical (see `TestUpgrade10NoLogicChanged`). The original
`python3 app.py --selftest` still passes with all its 16 sections, and every
module still imports and exposes the same API.

The new code is **additive**:

```
tradersbot.py   the OFFLINE signal engine, chart renderer, dashboard store
botscript.py    the scanner-script harness: the request to JMAK, the contract, validation,
                storage, and running the script JMAK wrote (no compiler, no rule engine)
profiles.py     user profiles, backup & restore
selfrepair.py   self diagnosis & repair
tests/          test_upgrades.py — 110 tests for the upgrades + regressions
```

---

## HTTP API — the new endpoints

| method | path | body | does |
| --- | --- | --- | --- |
| GET | `/api/tradersbot` | — | settings, modes, **the scanner-script state** (`script`) + the build state (`script_build`), signals, scanner state, account |
| POST | `/api/tradersbot/build` | `{id?}` | **the AI request** — ask JMAK to write (or rewrite) the scanner script for that strategy; returns a job id to poll with `/api/tradersbot/job` |
| POST | `/api/tradersbot/compile` | `{id?}` | old name of `/api/tradersbot/build` — there is no compiler any more, it asks JMAK too |
| GET | `/api/tradersbot/script?id=` | — | the scanner script JMAK wrote for that strategy: its state **and its source** |
| POST | `/api/tradersbot/script/delete` | `{id?}` | forget the scanner script (the bot will not scan until JMAK writes a new one) |
| POST | `/api/tradersbot/settings` | any Traders Bot setting | save (starts/stops auto-scan) |
| POST | `/api/tradersbot/scan` | `{symbols?}` | run one offline scan |
| POST | `/api/tradersbot/auto` | `{on}` | start / stop the background auto-scan |
| POST | `/api/tradersbot/enter` | `{id}` | mode 2 — place that one trade |
| POST | `/api/tradersbot/enter_all` | `{}` | mode 2 — place every fully-confirmed signal |
| POST | `/api/tradersbot/ai` | `{id}` | mode 3 — hand the signal to the JMAK agent |
| POST | `/api/tradersbot/chat` | `{text}` | mode 3 — talk to JMAK during a trade |
| GET | `/api/tradersbot/job?id=` | — | poll an AI job (`running` / `done` / `error`) |
| GET | `/api/tradersbot/chart?id=&theme=` | — | the signal chart as **image/png** |
| POST | `/api/tradersbot/drawings/add` | `{symbol, kind, price, price2?, label?, color?}` | add a drawing |
| POST | `/api/tradersbot/drawings/delete` | `{id}` | remove a drawing |
| POST | `/api/tradersbot/signal/delete` | `{id}` | remove one signal from the dashboard |
| POST | `/api/tradersbot/signals/clear` | `{}` | clear the dashboard |
| GET | `/api/profiles` | — | profiles, the active one, the backups |
| POST | `/api/profiles/create` | `{name, clone?, note?}` | new profile |
| POST | `/api/profiles/activate` | `{id}` | switch profile |
| POST | `/api/profiles/rename` | `{id, name}` | rename |
| POST | `/api/profiles/delete` | `{id}` | delete (not the active one) |
| POST | `/api/profiles/backup` | `{id?, label?}` | write a backup zip |
| POST | `/api/profiles/restore` | `{name, id?, as_new?}` | restore a backup |
| POST | `/api/profiles/backup/delete` | `{name}` | delete a backup |
| GET | `/api/diagnose` | — | run the self diagnosis |
| POST | `/api/repair` | `{optional?}` | repair everything fixable |
| POST | `/api/hard_stop` | `{}` | **HARD STOP** |
| POST | `/api/disconnect` | `{}` | close the port and the app |

`POST /api/strategies/save` now also starts the AI request in the background
and returns `script` (the scanner-script state) and `build_job` (the job id to
poll). Pass `{"auto_build": false}` to save without asking JMAK.

`POST /api/settings` now also accepts `{"theme": "light" | "dark"}`, and
`GET /api/status` returns `theme` and `profile`.

---

## ✅ Tests for the upgrades

```bash
python3 tests/test_upgrades.py          # 110 tests, ~7 s
python3 -m unittest discover -s tests   # same thing
python3 -m pytest tests -q              # if pytest is installed
python3 app.py --selftest               # now prints section [16] too
```

Every test runs in its own throw-away `$JMAK_HOME`, so your real `~/.jmak` is
never touched. The suite covers:

| class | what it proves |
| --- | --- |
| `TestUpgrade1ClickOutside` | the backdrop handler exists, a drag out of the dialog does not close it, Esc works, a confirmation is answered (not lost) |
| `TestUpgrade2TradingSection` | the rename everywhere, and that no user-facing "Strategy Mode" is left |
| `TestUpgrade3TradersBot` | the 3 modes, settings clamping, the candle parser (CSV / JSON / junk), EMA·SMA·RSI·ATR, FVG + swings, a signal is confirmed, **the scanner places no order**, mode 2 places `place_market_order` + `modify_position` and is refused by the risk gate, mode 3's brief |
| `TestUpgrade3bAiWrittenScanner` | the bot has **no rule engine and no compiler**; the request JMAK receives carries your exact steps, the path and the contract; the script is validated (syntax, contract, shape, smoke test, determinism) and **rejected if it touches the network, an AI or MetaTrader**; a rejected script is never stored; JMAK is asked again with the reason; a script pasted in the reply is saved too; the checklist is **your** steps; scanning calls **no AI**; editing the strategy makes the script **stale**; a failed rebuild keeps the working script; the Hard Stop aborts a build; the viewer / forget endpoints |
| `TestUpgrade4ChartImage` | the chart is a real PNG, light ≠ dark, **user drawings change the image**, drawings are per symbol |
| `TestUpgrade5RiskAndTarget` | one merged tab, the 24 old field ids still there, the plain-English labels, the same two save endpoints |
| `TestUpgrade6HardStopDisconnect` | the buttons and the server methods, what the Hard Stop really stops |
| `TestUpgrade7Profiles` | create / list / rename / delete, switching keeps each user's data apart, backup → wipe → restore round-trip, zip manifest, path-traversal refused, empty backup refused |
| `TestUpgrade8SelfRepair` | 40+ checks, a corrupt file is found, repaired **and kept**, missing folders recreated, `.tmp` cleaned, a broken plugin quarantined, idempotent |
| `TestUpgrade9ThemeAndResponsive` | the light theme block, the toggle + persistence, no hardcoded dark colours left in the rules, every breakpoint |
| `TestUpgrade10NoLogicChanged` | the desk maths is **identical to the previous folder**, the original selftest still passes, every module imports |
| `TestHttpSurface` | the real server: the UI is served, every new + old endpoint answers, **`/api/disconnect` really closes the port** |

> **Note.** The `test_strategy.py` / `test_desk.py` / `test_macos.py` files the
> older sections of this README mention are **not shipped** in this folder —
> they were part of a different distribution. Everything they described is
> still verified, by `python3 app.py --selftest` (all 16 sections) and by
> `tests/test_upgrades.py`.


---

## Data

Settings, sessions, learnings, plugins and attachments live in `~/.jmak/`
(`$JMAK_HOME` overrides it — the tests and a second install use that):

```
~/.jmak/settings.json     ~/.jmak/sessions.json    ~/.jmak/learnings.json
~/.jmak/plugins/          ~/.jmak/attachments/     ~/.jmak/mcp_servers.json
~/.jmak/shortcuts/JMAK.command
~/.jmak/strategies.json   ~/.jmak/journal.jsonl    <- Trading section strategy + journal
~/.jmak/desk.json         ~/.jmak/signals.jsonl    <- risk · target · signal terminal
~/.jmak/mt5.json                                   <- MT5 account (0600)

~/.jmak/tradersbot.json           <- 🤖 Traders Bot settings (mode, symbols, which strategy)
~/.jmak/bot_scanners/<id>.py      <- the scanner script JMAK wrote for that strategy
~/.jmak/bot_scanners/index.json   <- what JMAK built, when, for which strategy version
~/.jmak/tradersbot_signals.json   <- the signal dashboard (latest signals + candles)
~/.jmak/tradersbot_drawings.json  <- your own chart drawings, per symbol

~/.jmak/profiles.json                 <- 👤 the profile registry + who is active
~/.jmak/profiles/<id>/…               <- one saved folder per profile
~/.jmak/backups/jmak-<name>-<ts>.zip  <- full backup archives
```

Everything a user owns lives inside that one folder — which is exactly why a
**profile** and a **backup** can carry the whole user. Back up from **👤
Profiles**, and check the install any time with **🩺 Self Diagnosis**.

---

## Known limits

- **Brightness** — macOS exposes no public brightness API; `brightness_get` /
  `brightness_set` work only when the `brightness` CLI is installed, otherwise
  they return an honest "not scriptable" message.
- **`wifi_toggle`** uses `networksetup -setairportpower en0` (Wi-Fi device `en0`).
- **`unlock_screen`** cannot be scripted on macOS (the login window needs the
  password typed by a person).
- **`cliclick` is needed for input automation** — without it `tap` / `swipe` /
  `scroll` / `type_text` report that clearly (`brew install cliclick`).
- **`read_screen` OCR** needs pyobjc (Vision). Without it `ui_dump` still
  returns the accessibility text when pyobjc's AXUIElement is available.
- **Not everything is scriptable** — some apps (games, custom-drawn UIs) expose
  no accessibility tree; the agent reports what failed rather than guessing.
- **MetaTrader 5 on macOS** needs the MetaTrader 5.app (Wine) bundle, and the
  very first connect after a fresh install spends ~10 s inside Wine; that is
  paid at start-up, not on an order.

## Licence

MIT
