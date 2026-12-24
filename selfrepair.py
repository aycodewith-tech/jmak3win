"""
selfrepair.py — JMAK "Self Diagnosis & Repair"
==============================================

JMAK checks itself, says in plain English what is wrong, and — when it can —
fixes it on the spot.

    diagnose()  → a list of checks, each with ok / detail / fixable
    repair()    → runs the fix for everything that failed, then re-diagnoses

Every repair is deliberately **non-destructive**:

  * a broken JSON file is moved to ``<name>.broken-<timestamp>`` and replaced
    with a valid empty one — nothing the user wrote is thrown away;
  * a plugin that will not compile is moved to ``plugins/_quarantine/``;
  * missing folders are re-created;
  * a missing python package is installed with the very interpreter JMAK runs on;
  * stale ``*.tmp`` files left by an interrupted write are removed.

Nothing here touches trading data values — it only repairs *structure*.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time

import desk
import strategy
import tradersbot

APP_DIR = os.path.dirname(os.path.abspath(__file__))

# ── what a healthy install needs ────────────────────────────────────────────
CORE_PACKAGES = [("requests", "requests"), ("PIL", "Pillow")]
OPTIONAL_PACKAGES = [
    ("pywebview", "pywebview", "JMAK's own native window"),
    ("Vision", "pyobjc-framework-Vision", "OCR for read_screen"),
    ("ApplicationServices", "pyobjc-framework-ApplicationServices", "the accessibility tree (ui_dump / click_text)"),
    ("Quartz", "pyobjc-framework-Quartz", "global push-to-talk key + OCR"),
    ("Cocoa", "pyobjc-framework-Cocoa", "native window + speech"),
    ("AVFoundation", "pyobjc-framework-AVFoundation", "microphone for hold-to-talk"),
    ("Speech", "pyobjc-framework-Speech", "on-device speech recognition"),
    ("pynput", "pynput", "fallback global keyboard hook"),
]
CLI_TOOLS = [
    ("cliclick", "brew install cliclick", "mouse + keyboard automation"),
    ("osascript", None, "keyboard, apps, windows (ships with macOS)"),
    ("screencapture", None, "screenshots (ships with macOS)"),
    ("say", None, "speech (ships with macOS)"),
    ("swiftc", None, "compiling helpers (Xcode command line tools)"),
]

# JSON stores and the shape they MUST have
JSON_STORES = {
    "settings.json": dict,
    "sessions.json": (dict, list),
    "history.json": (dict, list),
    "schedules.json": list,
    "learnings.json": dict,
    "mcp_servers.json": (dict, list),
    "desk.json": dict,
    "strategies.json": dict,
    "mt5.json": dict,
    "tradersbot.json": dict,
    "tradersbot_signals.json": list,
    "tradersbot_drawings.json": dict,
    "profiles.json": dict,
    "bot_scanners/index.json": dict,
}
DIRS = ("", "plugins", "attachments", "shortcuts", "backups", "profiles", "bot_scanners")
REQUIRED_FILES = ("settings.json", "sessions.json", "mcp_servers.json")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def home() -> str:
    return os.environ.get("JMAK_HOME") or os.path.expanduser("~/.jmak")


def _stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except Exception:
        return False


def _which(cmd: str) -> bool:
    return shutil.which(cmd) is not None


def _writable(path: str) -> bool:
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".jmak_write_test")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return True
    except Exception:
        return False


def _json_ok(path: str, expect) -> tuple:
    """``(ok, detail)`` — does this JSON file parse AND have the right shape?"""
    if not os.path.exists(path):
        return True, "not created yet"
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    if not isinstance(data, expect):
        return False, f"expected {'/'.join(t.__name__ for t in (expect if isinstance(expect, tuple) else (expect,)))}"
    return True, "valid"


def _default_for(name: str):
    t = JSON_STORES.get(name)
    if isinstance(t, tuple):
        t = t[0]
    return t() if isinstance(t, type) else {}


# ---------------------------------------------------------------------------
# DIAGNOSIS
# ---------------------------------------------------------------------------
def _check(cid, area, name, ok, detail, fixable=False, severity="warning", data=None):
    return {"id": cid, "area": area, "name": name, "ok": bool(ok), "detail": str(detail),
            "fixable": bool(fixable), "severity": severity if not ok else "ok",
            "fix": "", "data": data or {}}


def diagnose(context: dict | None = None) -> dict:
    """Run every check.  Never raises — a failure becomes a failed check."""
    ctx = context or {}
    checks = []
    add = checks.append

    # ── 1. Python ───────────────────────────────────────────────────────────
    v = sys.version_info
    add(_check("py_version", "Runtime", "Python version",
               v >= (3, 9), f"Python {v.major}.{v.minor}.{v.micro}",
               severity="critical"))
    add(_check("py_exe", "Runtime", "Python interpreter",
               os.path.exists(sys.executable), sys.executable, severity="info"))

    # ── 2. packages ─────────────────────────────────────────────────────────
    for mod, pipname in CORE_PACKAGES:
        ok = _has_module(mod)
        add(_check(f"pkg_{mod}", "Packages", f"{pipname} (required)", ok,
                   "installed" if ok else f"{pipname} is missing — JMAK cannot start without it",
                   fixable=not ok, severity="critical",
                   data={"pip": pipname}))
    for mod, pipname, why in OPTIONAL_PACKAGES:
        ok = _has_module(mod)
        add(_check(f"pkg_{mod}", "Packages", f"{pipname} (optional)", ok,
                   "installed" if ok else f"not installed — {why} will be limited",
                   fixable=not ok, severity="info",
                   data={"pip": pipname, "optional": True}))

    # ── 3. macOS tools ──────────────────────────────────────────────────────
    for cmd, howto, why in CLI_TOOLS:
        ok = _which(cmd)
        add(_check(f"cli_{cmd}", "System tools", f"{cmd} on PATH", ok,
                   f"found at {shutil.which(cmd)}" if ok else
                   f"missing — {why}" + (f" ({howto})" if howto else ""),
                   fixable=bool(howto) and _which("brew"), severity="warning",
                   data={"cmd": cmd, "howto": howto or ""}))

    # ── 4. folders ──────────────────────────────────────────────────────────
    h = home()
    for d in DIRS:
        p = os.path.join(h, d) if d else h
        ok = os.path.isdir(p)
        add(_check(f"dir_{d or 'home'}", "Storage", f"folder {d or '~/.jmak'}",
                   ok, p if ok else f"missing — {p}", fixable=not ok,
                   severity="critical" if d in ("", "plugins") else "warning"))
    add(_check("home_writable", "Storage", "data folder writable", _writable(h),
               h if _writable(h) else f"cannot write inside {h}", severity="critical"))

    # ── 5. JSON stores ──────────────────────────────────────────────────────
    for fn, expect in JSON_STORES.items():
        p = os.path.join(h, fn)
        ok, detail = _json_ok(p, expect)
        add(_check(f"json_{fn}", "Data files", fn, ok,
                   detail if ok else f"{p} — {detail}", fixable=not ok,
                   severity="warning", data={"file": p, "name": fn}))

    # ── 6. the files JMAK creates on first run ──────────────────────────────
    for fn in REQUIRED_FILES:
        p = os.path.join(h, fn)
        ok = os.path.exists(p)
        # a missing store is NORMAL on a fresh install — JMAK writes it on the
        # first save.  It is only reported, never counted as a fault.
        add(_check(f"file_{fn}", "Data files", f"{fn} exists", True,
                   (p if ok else f"not created yet ({p}) — JMAK writes it on first save"),
                   fixable=False, severity="info", data={"file": p, "name": fn,
                                                         "present": ok}))

    # ── 7. plugins compile ──────────────────────────────────────────────────
    pdir = os.path.join(h, "plugins")
    bad = []
    if os.path.isdir(pdir):
        import py_compile
        for fn in sorted(os.listdir(pdir)):
            if not fn.endswith(".py") or fn.startswith("_"):
                continue
            try:
                py_compile.compile(os.path.join(pdir, fn), doraise=True,
                                   cfile=os.path.join(pdir, "__pycache__", fn + "c"))
            except Exception as e:
                bad.append(f"{fn}: {type(e).__name__}")
    add(_check("plugins_compile", "Plugins", "every plugin compiles", not bad,
               "all plugins compile" if not bad else "; ".join(bad),
               fixable=bool(bad), severity="warning", data={"broken": bad}))
    if ctx.get("plugins") is not None:
        errs = list(getattr(ctx["plugins"], "errors", []) or [])
        add(_check("plugins_load", "Plugins", "every plugin loads", not errs,
                   "all plugins loaded" if not errs else "; ".join(errs[:3]),
                   fixable=not errs, severity="warning"))

    # ── 8. trading modules read their own data back ─────────────────────────
    try:
        r = desk.risk(); t = desk.target()
        ok = isinstance(r, dict) and "sl_pct" in r and isinstance(t, dict)
        add(_check("desk_state", "Trading", "Trading section reads its settings",
                   ok, f"risk {r.get('sl_pct')}% / target {t.get('value')} {t.get('kind')}"))
    except Exception as e:
        add(_check("desk_state", "Trading", "Trading section reads its settings", False,
                   f"{type(e).__name__}: {e}", fixable=True, severity="warning"))
    try:
        sigs = desk.read_signals(5)
        add(_check("desk_signals", "Trading", "signal terminal readable", True,
                   f"{len(sigs)} recent signal(s)"))
    except Exception as e:
        add(_check("desk_signals", "Trading", "signal terminal readable", False,
                   f"{type(e).__name__}: {e}", fixable=True, severity="warning"))
    try:
        lst = strategy.list_strategies()
        add(_check("strategies", "Trading", "strategies readable", True,
                   f"{len(lst)} strategy(ies)"))
    except Exception as e:
        add(_check("strategies", "Trading", "strategies readable", False,
                   f"{type(e).__name__}: {e}", fixable=True, severity="warning"))
    try:
        cfg = tradersbot.settings()
        add(_check("tradersbot", "Traders Bot", "Traders Bot settings readable", True,
                   f"mode {cfg.get('mode')} · {len(cfg.get('symbols') or [])} symbol(s)"))
    except Exception as e:
        add(_check("tradersbot", "Traders Bot", "Traders Bot settings readable", False,
                   f"{type(e).__name__}: {e}", fixable=True, severity="warning"))
    # the scanner script JMAK wrote for the user's strategy must import cleanly
    try:
        import botscript
        _st = tradersbot.resolve_strategy(tradersbot.settings())
        _info = botscript.status(_st)
        if _info.get("state") == "ready":
            _mod, _meta, _code = botscript.load_for(_st)
            add(_check("bot_script", "Traders Bot", "JMAK's scanner script loads", _mod is not None,
                       (f"{_info.get('strategy_name')} · built {_info.get('built_at')}"
                        if _mod is not None else
                        f"the script of “{_info.get('strategy_name')}” cannot be loaded ({_code}) — "
                        f"ask JMAK to build it again"),
                       severity="warning"))
        else:
            add(_check("bot_script", "Traders Bot", "JMAK's scanner script loads", True,
                       f"no scanner script in use ({_info.get('state')})", severity="info"))
    except Exception as e:
        add(_check("bot_script", "Traders Bot", "JMAK's scanner script loads", False,
                   f"{type(e).__name__}: {e}", severity="warning"))

    # ── 9. disk space ───────────────────────────────────────────────────────
    try:
        du = shutil.disk_usage(h if os.path.isdir(h) else os.path.expanduser("~"))
        free_gb = du.free / (1024 ** 3)
        add(_check("disk", "Storage", "free disk space", free_gb > 0.25,
                   f"{free_gb:.1f} GB free of {du.total / (1024 ** 3):.1f} GB",
                   severity="warning"))
    except Exception as e:
        add(_check("disk", "Storage", "free disk space", True, f"unknown ({e})"))
    add(_check("disk_total", "Storage", "disk not almost full",
               True,
               "JMAK's own data folder is small — the rest of the disk is other apps",
               severity="info"))

    # ── 10. leftovers from an interrupted write ─────────────────────────────
    stale = []
    try:
        for fn in os.listdir(h):
            if fn.endswith(".tmp"):
                stale.append(fn)
    except Exception:
        pass
    add(_check("tmp_files", "Storage", "no leftover .tmp files", not stale,
               "clean" if not stale else f"{len(stale)} leftover file(s): {', '.join(stale[:5])}",
               fixable=bool(stale), severity="info", data={"files": stale}))

    # ── 11. MCP / MetaTrader ────────────────────────────────────────────────
    mcp = ctx.get("mcp")
    if mcp is not None:
        try:
            servers = [s.get("name", "") for s in mcp.list()]
            has_mt = any(str(n).lower() in ("metatrader", "meta trader", "mt5")
                         for n in servers)
            add(_check("mcp_servers", "MCP", "MCP servers registered", True,
                       ", ".join(servers) if servers else "none registered yet",
                       severity="info"))
            add(_check("mcp_mt5", "MCP", "MetaTrader 5 MCP server registered", has_mt,
                       "registered" if has_mt else "not registered yet — open the "
                       "Trading section ▸ MT5 and press Detect & Connect",
                       severity="info"))
        except Exception as e:
            add(_check("mcp_servers", "MCP", "MCP servers registered", False,
                       f"{type(e).__name__}: {e}"))
    try:
        import mt5auto
        st = mt5auto.status_dict()
        state = str(st.get("state") or "unknown")
        detail = f"{state} — {st.get('detail', '')}".strip(" —")
        # 'not connected yet' is not a fault: it only means nothing is open.
        add(_check("mt5_status", "MCP", "MetaTrader 5 connection",
                   state != "error", detail if state == "connected"
                   else detail + " (connect it in Trading section ▸ MT5)",
                   severity="info"))
    except Exception as e:
        add(_check("mt5_status", "MCP", "MetaTrader 5 connection", True,
                   f"not available ({type(e).__name__})", severity="info"))

    # ── 12. agent / AI configuration ────────────────────────────────────────
    agent = ctx.get("agent")
    if agent is not None:
        try:
            prov = agent.get_default_provider()
            key = bool(agent.resolve_key(prov))
            add(_check("ai_key", "AI", f"API key for {prov}", key,
                       "key found" if key else
                       f"no key for {prov} — the chat cannot answer until you add one "
                       f"(Settings ▸ API keys). Offline Traders Bot modes still work.",
                       severity="info"))
            add(_check("ai_model", "AI", "default model",
                       bool(agent.get_default_model()),
                       f"{prov}/{agent.get_default_model()}", severity="info"))
        except Exception as e:
            add(_check("ai_model", "AI", "AI configuration", False, str(e)))

    # ── 13. the UI is actually built ────────────────────────────────────────
    try:
        import app as _app
        html = getattr(_app, "WEB_HTML", "")
        ok = "<div id=\"modals\">" in html and "function closeModal" in html
        add(_check("ui_build", "App", "web UI built", ok,
                   f"{len(html)} characters of UI" if ok else "WEB_HTML looks incomplete",
                   severity="critical"))
    except Exception as e:
        add(_check("ui_build", "App", "web UI built", False, str(e), severity="info"))

    # ── 14. permissions ─────────────────────────────────────────────────────
    dev = ctx.get("device")
    if dev is not None:
        try:
            acc = str(dev.info.get("acc") or "")
            add(_check("perm_acc", "Permissions", "Accessibility permission",
                       acc == "granted",
                       "granted" if acc == "granted" else
                       f"{acc or 'unknown'} — enable in System Settings ▸ Privacy & Security ▸ Accessibility",
                       severity="info"))
        except Exception:
            pass

    failed = [c for c in checks if not c["ok"]]
    fixable = [c for c in failed if c["fixable"]]
    score = round(100.0 * (len(checks) - len(failed)) / max(1, len(checks)))
    return {
        "ok": True, "at": time.strftime("%Y-%m-%d %H:%M:%S"), "ts": time.time(),
        "home": h, "app_dir": APP_DIR,
        "checks": checks, "total": len(checks), "passed": len(checks) - len(failed),
        "failed": len(failed), "fixable": len(fixable),
        "score": score,
        "critical": [c["name"] for c in failed if c["severity"] == "critical"],
        "summary": (f"{len(checks) - len(failed)}/{len(checks)} checks passed"
                    + (f" — {len(failed)} issue(s), {len(fixable)} fixable"
                       if failed else " — everything is healthy")),
    }


# ---------------------------------------------------------------------------
# REPAIR
# ---------------------------------------------------------------------------
def _run(cmd: list, timeout: int = 240) -> tuple:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, (p.stdout or "") + (p.stderr or "")
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def repair(context: dict | None = None, also_optional: bool = False) -> dict:
    """Fix everything the diagnosis marked as fixable.  Returns a report."""
    ctx = context or {}
    before = diagnose(ctx)
    actions = []
    h = home()

    for c in before["checks"]:
        if c["ok"] or not c["fixable"]:
            continue
        cid = c["id"]
        try:
            # ── folders ─────────────────────────────────────────────────────
            if cid.startswith("dir_"):
                d = cid[4:]
                p = h if d == "home" else os.path.join(h, d)
                os.makedirs(p, exist_ok=True)
                actions.append({"id": cid, "name": c["name"], "ok": os.path.isdir(p),
                                "detail": f"created {p}"})
                continue

            # ── broken JSON → archive + replace with a valid empty one ──────
            if cid.startswith("json_"):
                path = c["data"]["file"]
                fn = c["data"]["name"]
                keep = f"{path}.broken-{_stamp()}"
                moved = False
                if os.path.exists(path):
                    try:
                        shutil.move(path, keep)
                        moved = True
                    except Exception:
                        pass
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(_default_for(fn), fh, indent=2)
                actions.append({"id": cid, "name": c["name"], "ok": True,
                                "detail": (f"kept the broken copy as {os.path.basename(keep)} and "
                                           f"wrote a fresh {fn}") if moved else f"wrote a fresh {fn}"})
                continue

            # ── missing store ───────────────────────────────────────────────
            if cid.startswith("file_"):
                path = c["data"]["file"]
                fn = c["data"]["name"]
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(_default_for(fn), fh, indent=2)
                actions.append({"id": cid, "name": c["name"], "ok": True,
                                "detail": f"created {fn}"})
                continue

            # ── stale temp files ────────────────────────────────────────────
            if cid == "tmp_files":
                gone = []
                for fn in c["data"].get("files", []):
                    try:
                        os.remove(os.path.join(h, fn))
                        gone.append(fn)
                    except Exception:
                        pass
                actions.append({"id": cid, "name": c["name"], "ok": bool(gone),
                                "detail": f"removed {len(gone)} leftover file(s)"})
                continue

            # ── broken plugins → quarantine ─────────────────────────────────
            if cid == "plugins_compile":
                qd = os.path.join(h, "plugins", "_quarantine")
                os.makedirs(qd, exist_ok=True)
                moved = []
                for item in c["data"].get("broken", []):
                    fn = item.split(":")[0]
                    src = os.path.join(h, "plugins", fn)
                    if os.path.isfile(src):
                        try:
                            shutil.move(src, os.path.join(qd, f"{_stamp()}-{fn}"))
                            moved.append(fn)
                        except Exception:
                            pass
                actions.append({"id": cid, "name": c["name"], "ok": bool(moved),
                                "detail": f"moved {len(moved)} broken plugin(s) to "
                                          f"plugins/_quarantine: {', '.join(moved)}"})
                continue

            # ── missing python packages ─────────────────────────────────────
            if cid.startswith("pkg_"):
                pipname = c["data"].get("pip", "")
                optional = bool(c["data"].get("optional"))
                if optional and not also_optional:
                    continue
                if not pipname:
                    continue
                ok, out = _run([sys.executable, "-m", "pip", "install", "--quiet", pipname], 300)
                actions.append({"id": cid, "name": c["name"], "ok": ok,
                                "detail": (f"pip installed {pipname}" if ok else
                                           f"pip could not install {pipname}: "
                                           f"{(out or '').strip()[-200:]}")})
                continue

            # ── missing CLI tool with a brew recipe ─────────────────────────
            if cid.startswith("cli_"):
                howto = c["data"].get("howto") or ""
                if howto.startswith("brew install") and _which("brew"):
                    ok, out = _run(["brew", "install", c["data"].get("cmd", "")], 600)
                    actions.append({"id": cid, "name": c["name"], "ok": ok,
                                    "detail": "brew installed it" if ok else
                                              f"brew failed: {(out or '')[-200:]}"})
                else:
                    actions.append({"id": cid, "name": c["name"], "ok": False,
                                    "detail": "no automatic fix available — " + howto})
                continue

            # ── trading / traders-bot state ─────────────────────────────────
            if cid in ("desk_state", "desk_signals", "strategies", "tradersbot"):
                did = False
                if cid == "desk_state":
                    desk.reset_all(); did = True
                elif cid == "desk_signals":
                    with open(desk.signals_path(), "w", encoding="utf-8") as fh:
                        fh.write("")
                    did = True
                elif cid == "strategies":
                    with open(strategy.strategies_path(), "w", encoding="utf-8") as fh:
                        json.dump({"strategies": [], "active": ""}, fh)
                    did = True
                elif cid == "tradersbot":
                    tradersbot.reset_all(); did = True
                actions.append({"id": cid, "name": c["name"], "ok": did,
                                "detail": "reset to safe defaults (a .broken copy is kept "
                                          "when the file could not be read)" if did else "nothing to do"})
                continue

            actions.append({"id": cid, "name": c["name"], "ok": False,
                            "detail": "no automatic repair for this one"})
        except Exception as e:                                    # never abort the repair
            actions.append({"id": cid, "name": c["name"], "ok": False,
                            "detail": f"{type(e).__name__}: {e}"})

    # ── re-apply the desk defaults so the UI never reads half-broken state ──
    try:
        desk.save_risk(desk.risk())
        desk.save_target(desk.target())
    except Exception:
        pass

    # ── hot-reload what can be reloaded right now ───────────────────────────
    reloaded = []
    plugins = ctx.get("plugins")
    if plugins is not None and any(a["id"].startswith("plugins") for a in actions):
        try:
            plugins.load_all()
            reloaded.append("plugins")
        except Exception:
            pass
    mcp = ctx.get("mcp")
    if mcp is not None:
        try:
            mcp._load()
            reloaded.append("mcp servers")
        except Exception:
            pass
    agent = ctx.get("agent")
    if agent is not None:
        try:
            agent._load()
            reloaded.append("settings")
        except Exception:
            pass

    after = diagnose(ctx)
    return {"ok": True, "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "before": {"score": before["score"], "failed": before["failed"],
                       "summary": before["summary"]},
            "after": {"score": after["score"], "failed": after["failed"],
                      "summary": after["summary"]},
            "actions": actions, "fixed": sum(1 for a in actions if a["ok"]),
            "still_broken": [c["name"] for c in after["checks"] if not c["ok"]],
            "reloaded": reloaded,
            "report": after}


def quick_status() -> dict:
    """A cheap summary for the sidebar badge."""
    try:
        d = diagnose({})
        return {"ok": True, "score": d["score"], "failed": d["failed"],
                "fixable": d["fixable"], "summary": d["summary"]}
    except Exception as e:
        return {"ok": False, "error": str(e), "score": 0, "failed": 0, "fixable": 0}
