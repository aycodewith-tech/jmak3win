"""
botscript.py — the Traders Bot *scanner-script* harness (JMAK writes it, the bot runs it)
=========================================================================================

The Traders Bot has **no rule engine of its own**.  It does not read the user's strategy
either — there is no strategy compiler here and no built-in rule set.  Instead:

    1. the user saves a strategy in the Trading section;
    2. JMAK (the AI agent) is asked — through :func:`build_prompt` — to write a small
       Python *scanner script* that implements that exact strategy;
    3. the script is validated (:func:`validate`), stored under
       ``$JMAK_HOME/bot_scanners/<strategy id>.py`` and from then on the Traders Bot
       simply **imports it and calls** ``scan(candles, ctx)`` on every scan.

So the AI is used **once, at build time**.  Scanning itself stays offline: the harness
fetches candles from MetaTrader 5 (MCP server or the local ``MetaTrader5`` connection)
and the script — plain Python, stdlib only — decides.

What a scanner script must look like
------------------------------------
    SCANNER_API = 1

    def scan(candles, ctx):
        # candles: oldest → newest, dicts with time/open/high/low/close/volume
        # ctx    : {"symbol", "timeframe", "config", "helpers"}
        return {"side": "BUY" | "SELL" | "",
                "confidence": 0-100 (optional),
                "steps": [{"name": "...", "ok": True/False, "detail": "..."}, ...],
                "notes": "..."}

The ``steps`` list is the checklist shown on the dashboard — one entry per step of the
user's own strategy.

This module never places an order, never talks to an exchange and never calls an AI
model.  It only stores, validates, loads and runs the script JMAK wrote.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import threading
import time
import types

API_VERSION = 1
DIRNAME = "bot_scanners"          # $JMAK_HOME/bot_scanners
INDEX_NAME = "index.json"
SCRIPT_SUFFIX = ".py"
SAMPLE_BARS = 240
# Checklist text limits.  They exist only as a sanity guard against a runaway
# script returning megabytes of text — they must never cut the user's own step.
# strategy.MAX_TEXT is 500 per step, so these leave a very wide margin.
NAME_MAX = 2000                  # step name (the user's step, word for word)
DETAIL_MAX = 2000                # what the chart showed for that step
NOTES_MAX = 2000                 # the script's free-text notes

_LOCK = threading.RLock()
_MODULES = {}                     # (sid, source_hash) → imported module

# ── what a scanner script may NOT import ────────────────────────────────────
_NO_NET = ("socket", "ssl", "requests", "urllib", "urllib2", "urllib3", "httpx",
           "aiohttp", "http", "ftplib", "smtplib", "telnetlib", "websocket",
           "websockets", "xmlrpc", "subprocess")
_NO_AI = ("openai", "anthropic", "google", "groq", "litellm", "ollama", "mistralai",
          "cohere", "transformers", "huggingface_hub", "langchain")
_NO_MT = ("MetaTrader5", "mt5", "mt5_linux")
FORBIDDEN = {}
for _n in _NO_NET:
    FORBIDDEN[_n] = ("this scanner runs offline — the script may not use the network "
                     f"(import {_n})")
for _n in _NO_AI:
    FORBIDDEN[_n] = ("the scanner uses no AI and no API tokens — the script may not "
                     f"import {_n}")
for _n in _NO_MT:
    FORBIDDEN[_n] = ("JMAK hands the script the candles — it must not connect to "
                     f"MetaTrader itself (import {_n})")

# the messages the Traders Bot shows when there is no usable script
MISSING = (
    "No scanner script yet. The Traders Bot has no rules of its own and no built-in "
    "strategy compiler — JMAK must write the scanner for your strategy first. Open the "
    "Traders Bot → “Strategy & scan settings” and press “🤖 Ask JMAK to build the scanner "
    "script”. After that the script runs offline: no AI, no API tokens."
)
STALE = (
    "Your strategy changed after JMAK built the scanner script, so the script no longer "
    "matches your steps. Press “🤖 Ask JMAK to build the scanner script” to have JMAK "
    "rebuild it for the new strategy."
)
FAILED = (
    "JMAK's last scanner script for this strategy was rejected and is not being used. "
    "Press “🤖 Ask JMAK to build the scanner script” to try again."
)


# ---------------------------------------------------------------------------
# tiny helpers / paths
# ---------------------------------------------------------------------------
def _tb():
    import tradersbot
    return tradersbot


def _iso(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts or time.time()))


def home() -> str:
    return _tb().home()


def base_dir() -> str:
    return os.path.join(home(), DIRNAME)


def index_path() -> str:
    return os.path.join(base_dir(), INDEX_NAME)


def safe_sid(sid) -> str:
    s = re.sub(r"[^\w\-.]", "_", str(sid or "")).strip("._") or "strategy"
    return s[:80]


def script_path(sid) -> str:
    return os.path.join(base_dir(), safe_sid(sid) + SCRIPT_SUFFIX)


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.replace(tmp, path)


def _write_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)


def _read_json(path: str):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


def read_index() -> dict:
    d = _read_json(index_path())
    return d if isinstance(d, dict) else {}


# ---------------------------------------------------------------------------
# the strategy → what the script has to implement
# ---------------------------------------------------------------------------
def steps_of(strategy: dict | None) -> list:
    """The enabled step texts of a saved strategy, in order."""
    out = []
    for s in ((strategy or {}).get("steps") or []):
        if isinstance(s, dict):
            if s.get("enabled", True) is False:
                continue
            text = str(s.get("text") or "").strip()
        else:
            text = str(s).strip()
        if text:
            out.append(text)
    return out


def strategy_hash(strategy: dict | None) -> str:
    """Fingerprint of the strategy a script was written for."""
    st = strategy or {}
    blob = json.dumps({"name": str(st.get("name") or ""),
                       "steps": steps_of(st)}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(blob.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# the contract — shown to JMAK, and quoted back when a script is rejected
# ---------------------------------------------------------------------------
def contract_text() -> str:
    return (
        "SCANNER_API = 1\n"
        "\n"
        "def scan(candles, ctx):\n"
        "    \"\"\"Return the verdict of the user's strategy for these candles.\"\"\"\n"
        "    ...\n"
        "    return {\n"
        "        \"side\": \"BUY\",          # \"BUY\", \"SELL\" or \"\" (no trade right now)\n"
        "        \"confidence\": 80,        # 0-100, optional\n"
        "        \"steps\": [               # ONE entry per step of the user's strategy\n"
        "            {\"name\": \"<the user's step, word for word>\",\n"
        "             \"ok\": True,          # did that step pass on THIS chart?\n"
        "             \"detail\": \"<what the chart actually showed>\"},\n"
        "        ],\n"
        "        \"notes\": \"\"\n"
        "    }\n"
        "\n"
        "candles : list of dicts, OLDEST FIRST — the newest candle is candles[-1].\n"
        "          keys: \"time\" (text), \"open\", \"high\", \"low\", \"close\", \"volume\" (numbers)\n"
        "          That is the CHART timeframe.\n"
        "\n"
        "REQUIRED_TIMEFRAMES = (\"D1\", \"H4\", \"H1\", \"M2\")   # module level, optional\n"
        "          Declare every timeframe your strategy's steps are written for\n"
        "          (anything other than the chart timeframe).  JMAK reads this\n"
        "          tuple and fetches those frames from MetaTrader before it calls\n"
        "          scan().  At most 8 codes.  A frame MetaTrader cannot supply is\n"
        "          left out of ctx[\"frames\"] — aggregate from what you did get.\n"
        "                  M15 chart + D1/H4/H1/M2 declared is the normal case.\n"
        "\n"
        "ctx     : {\"symbol\": \"EURUSD\", \"timeframe\": \"M15\",\n"
        "           \"frames\": {\"M15\": [...], \"D1\": [...], \"H4\": [...],\n"
        "                      \"H1\": [...], \"M2\": [...]},\n"
        "                     # candles per timeframe, OLDEST FIRST — every code in\n"
        "                     # REQUIRED_TIMEFRAMES plus the chart timeframe (that one\n"
        "                     # is always present).  Missing = not supplied.\n"
        "           \"config\": {...the Traders Bot settings...},\n"
        "           \"helpers\": {\n"
        "               \"ema(values, n)\", \"sma(values, n)\", \"rsi(values, n=14)\",\n"
        "               \"atr(candles, n=14) -> float\",\n"
        "               \"swing_points(candles, left=2, right=2) -> (highs, lows)\",\n"
        "               \"find_fvgs(candles) -> [{\"side\",\"top\",\"bottom\",\"index\",\"filled\"}]\",\n"
        "               \"closes(candles) -> [close, ...]\"\n"
        "           }}\n"
        "return  : the dict above, or None when the strategy gives nothing on this chart."
    )


# ---------------------------------------------------------------------------
# the request JMAK receives
# ---------------------------------------------------------------------------
def build_prompt(strategy: dict | None, cfg: dict | None = None,
                 errors: list | None = None) -> str:
    """The message that asks JMAK (the AI) to write the scanner script."""
    st = strategy or {}
    cfg = dict(cfg or {})
    sid = str(st.get("id") or "")
    steps = steps_of(st)
    numbered = "\n".join(f"  {i + 1}. {t}" for i, t in enumerate(steps)) or "  (no steps saved)"
    path = script_path(sid)

    head = (
        "TRADERS BOT — REQUEST: WRITE THE OFFLINE SCANNER SCRIPT FOR MY STRATEGY.\n\n"
        "You are JMAK. The user saved a trading strategy in JMAK's Trading section and the "
        "Traders Bot now needs a scanner that hunts exactly that strategy on MetaTrader 5.\n"
        "The Traders Bot has NO rules of its own and NO built-in strategy compiler: you write "
        "the scanner as a Python file, JMAK stores it and then imports it and calls "
        "scan(candles, ctx) on every scan.\n"
        "At scan time there is no AI, no API token and no internet: your script IS the brain "
        "of the scanner, so it must implement the user's steps literally.\n\n"
    )
    strat = (
        f"════════ THE USER'S STRATEGY ════════\n"
        f"name : {st.get('name') or '(unnamed)'}\n"
        f"steps — implement EVERY one of them, in this order:\n{numbered}\n"
        f"═════════════════════════════════════\n\n"
    )
    settings = (
        f"THE BOT WILL CALL YOUR SCRIPT WITH\n"
        f"  symbols        : {', '.join(cfg.get('symbols') or []) or '(the watchlist)'}\n"
        f"  chart timeframe: {cfg.get('timeframe') or 'M15'}\n"
        f"  confirm tf     : {cfg.get('confirm_timeframe') or '(none)'}\n"
        f"  candles handed over: about {int(cfg.get('candles') or 220)} per call\n"
        f"  extra timeframes   : whatever your REQUIRED_TIMEFRAMES declares — JMAK\n"
        f"                       fetches each of them from MetaTrader and puts them in\n"
        f"                       ctx[\"frames\"] (the chart timeframe is always there)\n\n"
    )
    where = (
        f"WHERE TO PUT THE FILE — exactly this path:\n"
        f"    {path}\n"
        f"Use your write_file tool:\n"
        f"    write_file(path=\"{path}\", content=\"<the whole script>\")\n"
        f"If you cannot write the file for any reason, reply with the whole script inside ONE "
        f"```python fenced block and JMAK will save it.\n\n"
    )
    contract = (
        "WHAT THE FILE MUST CONTAIN\n"
        "```python\n" + contract_text() + "\n```\n\n"
    )
    rules = (
        "RULES — THESE ARE ENFORCED, A SCRIPT THAT BREAKS ONE IS REJECTED\n"
        "  * OFFLINE FOR EVER. Pure Python, standard library only (math, statistics, ...).\n"
        "    Do NOT import socket / ssl / requests / urllib / http / httpx / aiohttp / "
        "websocket / ftplib / smtplib / subprocess — the scanner must never touch the "
        "network.\n"
        "    Do NOT import openai / anthropic / google / groq / litellm / ollama / "
        "transformers — no AI, no API tokens.\n"
        "    Do NOT import MetaTrader5 — JMAK fetches the candles and hands them to you.\n"
        "  * IMPLEMENT THE USER'S STEPS LITERALLY. The checklist on the dashboard is exactly "
        "the \"steps\" you return, so use the user's own wording for \"name\" and report one "
        "entry per step, in the same order. Do not invent conditions the user did not write, "
        "do not drop a step, do not soften one.\n"
        "  * \"side\" is your conclusion from those steps: \"BUY\" when the steps that point "
        "up are the ones passing, \"SELL\" when the steps that point down pass, \"\" when the "
        "strategy is not giving a trade right now. A step that is only a filter (a session, "
        "a volatility rule) must be reported too — if it fails, return \"side\": \"\".\n"
        "  * TIMEFRAMES ARE DECLARED, NOT ASSUMED. If a step is written for another "
        "timeframe (Daily, H4, H1, 2m …), put REQUIRED_TIMEFRAMES = (\"D1\", \"H4\", \"H1\", \"M2\") "
        "at module level and read those series from ctx[\"frames\"] — JMAK fetches each "
        "of them from MetaTrader, OLDEST FIRST like candles. Only aggregate from the chart "
        "candles when a frame is missing from ctx[\"frames\"]. Never assume the chart "
        "timeframe is 5m or 15m — it is ctx[\"timeframe\"].\n"
        "  * ONE SCRIPT, EVERY CHART. It is called for every symbol and every timeframe, so "
        "never hard-code a symbol, a price, a date or a fixed bar count. If there are not "
        "enough candles for the strategy, return \"side\": \"\" instead of crashing.\n"
        "  * DETERMINISTIC: same candles in → same answer out. No randomness, no clock, no "
        "file or network access, no global state that changes the answer.\n"
        "  * FAST: it is called once per symbol per scan with a few hundred candles.\n"
        "  * It never places an order and never touches the account — JMAK does the trading.\n\n"
    )
    tail = (
        "WHEN YOU ARE DONE\n"
        "Reply with a short plain-text summary, 3-6 lines: one line per user step saying how "
        "you implemented it, plus anything you had to assume. Do not paste the script in the "
        "reply if you already wrote the file.\n"
    )
    out = head + strat + settings + where + contract + rules + tail
    if errors:
        out = (
            "YOUR PREVIOUS ATTEMPT WAS REJECTED — fix it and write the file again.\n"
            "What was wrong with it:\n"
            + "".join(f"  - {e}\n" for e in errors)
            + "\n"
        ) + out
    return out


# ---------------------------------------------------------------------------
# reading the AI's answer
# ---------------------------------------------------------------------------
_FENCE = re.compile(r"```[ \t]*(?:python|py)?[ \t]*\r?\n(.*?)```", re.S | re.I)


def extract_code(reply: str) -> str:
    """Pull the scanner script out of JMAK's reply (fallback when it sent code
    in the message instead of writing the file)."""
    text = str(reply or "")
    blocks = [b for b in _FENCE.findall(text) if b.strip()]
    if blocks:
        good = [b for b in blocks if "def scan" in b or "SCANNER_API" in b]
        return max(good or blocks, key=len).strip() + "\n"
    if "def scan" in text:
        return text.strip() + "\n"
    return ""


# ---------------------------------------------------------------------------
# validation
# ---------------------------------------------------------------------------
def _imports_of(source: str) -> list:
    names = []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                names.append(a.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module.split(".")[0])
    return names


def forbidden_in(source: str) -> list:
    """The problems a script has with the offline rules."""
    out = []
    for nm in sorted(set(_imports_of(source))):
        if nm in FORBIDDEN:
            out.append(FORBIDDEN[nm])
    return out


def sample_candles(n: int = SAMPLE_BARS) -> list:
    """A deterministic synthetic series, used only to smoke-test a new script
    (no MetaTrader connection needed)."""
    import random
    rnd = random.Random(20240601)
    rows, p = [], 1.10000
    for i in range(n):
        drift = 0.00005 if (i % 50) < 34 else -0.00004
        o = p
        c = o + drift + rnd.uniform(-0.00008, 0.00008)
        h = max(o, c) + abs(rnd.uniform(0.0, 0.00006))
        l = min(o, c) - abs(rnd.uniform(0.0, 0.00006))
        rows.append({"time": "sample-%03d" % i, "open": round(o, 5), "high": round(h, 5),
                     "low": round(l, 5), "close": round(c, 5), "volume": 100.0})
        p = c
    return rows


def _side_of(v) -> str:
    s = str(v or "").strip().upper()
    if s in ("BUY", "LONG", "BULL", "BULLISH"):
        return "BUY"
    if s in ("SELL", "SHORT", "BEAR", "BEARISH"):
        return "SELL"
    return ""


def normalise(result) -> tuple:
    """``(verdict, problems)`` — shape-check whatever the script returned."""
    problems = []
    out = {"side": "", "confidence": None, "steps": [], "notes": ""}
    if result is None:
        return out, problems
    if not isinstance(result, dict):
        problems.append("scan() must return a dict like {\"side\": ..., \"steps\": [...]} "
                        f"(it returned {type(result).__name__})")
        return out, problems
    out["side"] = _side_of(result.get("side", result.get("direction")))
    conf = result.get("confidence")
    if conf is not None:
        try:
            out["confidence"] = max(0, min(100, int(round(float(conf)))))
        except Exception:
            problems.append("\"confidence\" must be a number between 0 and 100")
    raw = result.get("steps", result.get("checks", result.get("conditions")))
    if raw is None:
        raw = []
    if not isinstance(raw, (list, tuple)):
        problems.append("\"steps\" must be a list of {\"name\", \"ok\", \"detail\"} objects")
        raw = []
    for i, it in enumerate(raw):
        if not isinstance(it, dict):
            problems.append(f"step {i + 1} must be an object like "
                            "{\"name\": ..., \"ok\": true/false, \"detail\": ...}")
            continue
        name = str(it.get("name") or it.get("text") or it.get("step") or
                   f"step {i + 1}").strip()
        ok = it.get("ok", it.get("passed", it.get("pass", it.get("met", False))))
        detail = str(it.get("detail") or it.get("note") or it.get("why") or "")
        out["steps"].append({"name": name[:NAME_MAX], "ok": bool(ok),
                             "detail": detail[:DETAIL_MAX],
                             "directional": bool(it.get("directional", True))})
    out["notes"] = str(result.get("notes") or "")[:NOTES_MAX]
    return out, problems


def make_ctx(symbol: str = "", timeframe: str = "", cfg: dict | None = None,
             frames: dict | None = None) -> dict:
    """The ``ctx`` argument a scanner script receives.

    ``frames`` — ``{timeframe: candles}`` for every timeframe the script declared
    in its module-level ``REQUIRED_TIMEFRAMES`` plus the chart timeframe.  Every
    list is OLDEST FIRST, like ``candles``.  The key is always there (at least
    the chart timeframe), so ``ctx["frames"].get("D1")`` never raises.
    """
    tb = _tb()

    def closes(candles):
        return [float(c["close"]) for c in candles]

    chart_tf = str(timeframe or "").strip().upper()
    fr = {}
    for k, v in (frames or {}).items():
        code = str(k or "").strip().upper()
        if code and isinstance(v, (list, tuple)) and len(v):
            fr[code] = list(v)

    return {
        "symbol": str(symbol or "").strip(),          # the broker's own spelling
        "timeframe": chart_tf,
        "config": dict(cfg or {}),
        "frames": fr,
        "frames_available": sorted(fr.keys()),
        "helpers": {"ema": tb.ema, "sma": tb.sma, "rsi": tb.rsi, "atr": tb.atr,
                    "swing_points": tb.swing_points, "find_fvgs": tb.find_fvgs,
                    "closes": closes},
    }


def _last_error(exc: BaseException) -> str:
    import traceback
    tb = traceback.extract_tb(exc.__traceback__)
    where = ""
    if tb:
        fr = tb[-1]
        where = f" (line {fr.lineno} in {fr.name})"
    return f"{type(exc).__name__}: {exc}{where}"


def import_source(source: str, name: str = "jmak_bot_scanner"):
    """Compile + import the script into a fresh module (no file needed)."""
    mod = types.ModuleType(name)
    mod.__file__ = name + ".py"
    code = compile(source, mod.__file__, "exec")
    exec(code, mod.__dict__)          # noqa: S102 — the user's own AI wrote it
    return mod


def validate(source: str) -> dict:
    """Compile, import and smoke-test a scanner script.  Never raises."""
    rep = {"ok": False, "errors": [], "warnings": [], "api": 0, "has_scan": False,
           "steps": 0, "side": "", "checked_at": _iso()}
    text = str(source or "")
    if not text.strip():
        rep["errors"].append("the script is empty")
        return rep
    try:
        ast.parse(text)
    except SyntaxError as e:
        rep["errors"].append(f"the script does not parse — line {e.lineno}: {e.msg}")
        return rep

    rep["errors"].extend(forbidden_in(text))

    try:
        mod = import_source(text)
    except Exception as e:
        rep["errors"].append("the script raised while loading — " + _last_error(e))
        return rep

    api = getattr(mod, "SCANNER_API", None)
    try:
        rep["api"] = int(api) if api is not None else 0
    except Exception:
        rep["api"] = 0
    if api is None:
        rep["warnings"].append("SCANNER_API is missing (JMAK treats it as 1)")
        rep["api"] = 1
    elif rep["api"] != API_VERSION:
        rep["errors"].append(f"SCANNER_API is {api!r} — this JMAK expects {API_VERSION}")

    scan_fn = getattr(mod, "scan", None)
    rep["has_scan"] = callable(scan_fn)
    if not rep["has_scan"]:
        rep["errors"].append("the script has no callable scan(candles, ctx) — see the contract")
        return rep

    candles = sample_candles()
    try:
        res = scan_fn(candles, make_ctx("EURUSD", "H1", {}))
    except Exception as e:
        rep["errors"].append("scan() raised on the test candles — " + _last_error(e))
        return rep
    verdict, problems = normalise(res)
    rep["errors"].extend(problems)
    rep["steps"] = len(verdict["steps"])
    rep["side"] = verdict["side"]

    # the same candles must give the same answer
    try:
        again, _p = normalise(scan_fn(candles, make_ctx("EURUSD", "H1", {})))
        if again["side"] != verdict["side"]:
            rep["warnings"].append("scan() is not deterministic — two runs on the same "
                                   "candles gave different sides")
    except Exception as e:
        rep["errors"].append("scan() raised on the second test run — " + _last_error(e))
        return rep

    rep["ok"] = not rep["errors"]
    return rep


# ---------------------------------------------------------------------------
# storing / loading what JMAK wrote
# ---------------------------------------------------------------------------
def save(strategy: dict | None, source: str, agent: str = "", reply: str = "",
         report: dict | None = None) -> dict:
    """Validate and store a scanner script for one strategy."""
    st = strategy or {}
    sid = str(st.get("id") or "")
    if not sid:
        return {"ok": False, "error": "no strategy — nothing to build a scanner for",
                "errors": ["no strategy"], "warnings": []}
    rep = report or validate(source)
    ok = bool(rep.get("ok"))
    entry = {"strategy_id": sid, "strategy_name": str(st.get("name") or ""),
             "hash": strategy_hash(st), "steps": steps_of(st),
             "file": script_path(sid), "built_at": (_iso() if ok else ""),
             "tried_at": _iso(), "agent": agent or "",
             "api": rep.get("api", 0), "ok": bool(rep.get("ok")),
             "errors": list(rep.get("errors") or []),
             "warnings": list(rep.get("warnings") or []),
             "side_on_sample": rep.get("side", ""), "steps_returned": rep.get("steps", 0),
             "size": len(str(source or ""))}
    with _LOCK:
        if rep.get("ok"):
            _write_text(entry["file"], str(source))
            _write_json(script_path(sid) + ".meta.json", entry)
            _MODULES.clear()
        idx = read_index()
        idx[sid] = entry
        _write_json(index_path(), idx)
    out = dict(rep)
    out.update({"ok": ok, "strategy_id": sid, "file": entry["file"],
                "built_at": entry["built_at"], "tried_at": entry["tried_at"],
                "agent": entry["agent"], "strategy_name": entry["strategy_name"]})
    return out


def source_of(sid) -> str:
    """The script JMAK wrote, as text ("" when there is none)."""
    try:
        with open(script_path(sid), "r", encoding="utf-8") as fh:
            return fh.read()
    except Exception:
        return ""


def remove(sid) -> bool:
    with _LOCK:
        idx = read_index()
        had = bool(idx.pop(str(sid), None))
        if had or os.path.exists(index_path()):
            _write_json(index_path(), idx)
        for p in (script_path(sid), script_path(sid) + ".meta.json"):
            try:
                os.remove(p)
            except Exception:
                pass
        _MODULES.clear()
        return had


def status(strategy: dict | None) -> dict:
    """Everything the UI needs to know about the script of this strategy."""
    st = strategy or {}
    sid = str(st.get("id") or "")
    if not sid:
        return {"state": "no-strategy", "strategy_id": "", "strategy_name": "",
                "message": "Save a strategy in the 🎯 Trading section first — the Traders "
                           "Bot has no rules of its own."}
    meta = read_index().get(sid) or {}
    h = strategy_hash(st)
    if not meta:
        state, msg = "missing", MISSING
    elif meta.get("hash") != h:
        state, msg = "stale", STALE
    elif not meta.get("ok"):
        state, msg = "failed", FAILED
    elif not source_of(sid):
        state, msg = "missing", MISSING
    else:
        state, msg = "ready", ("JMAK's scanner script runs your strategy offline — "
                               "no AI, no API tokens.")
    return {
        "state": state, "strategy_id": sid, "strategy_name": str(st.get("name") or ""),
        "hash": h, "built_hash": meta.get("hash", ""),
        "built_at": meta.get("built_at", ""), "tried_at": meta.get("tried_at", ""),
        "agent": meta.get("agent", ""),
        "file": script_path(sid), "ok": bool(meta.get("ok")),
        "errors": list(meta.get("errors") or []), "warnings": list(meta.get("warnings") or []),
        "steps": steps_of(st), "steps_total": len(steps_of(st)),
        "steps_returned": meta.get("steps_returned", 0),
        "side_on_sample": meta.get("side_on_sample", ""),
        "size": meta.get("size", 0), "message": msg,
        "needs_build": state != "ready",
        "ready": state == "ready",
    }


def load_for(strategy: dict | None):
    """``(module, meta, code)`` — the script JMAK wrote for this strategy.

    ``code`` is "" when the script is usable, otherwise one of
    ``"no-strategy" | "missing" | "stale" | "failed" | "broken"``.
    """
    st = strategy or {}
    sid = str(st.get("id") or "")
    if not sid:
        return None, None, "no-strategy"
    meta = read_index().get(sid) or {}
    if not meta:
        return None, None, "missing"
    if meta.get("hash") != strategy_hash(st):
        return None, meta, "stale"
    if not meta.get("ok"):
        return None, meta, "failed"
    src = source_of(sid)
    if not src.strip():
        return None, meta, "missing"
    key = (sid, hashlib.sha1(src.encode("utf-8")).hexdigest())
    with _LOCK:
        mod = _MODULES.get(key)
    if mod is None:
        try:
            mod = import_source(src, "jmak_bot_scanner_" + safe_sid(sid))
        except Exception as e:
            meta = dict(meta)
            meta["load_error"] = _last_error(e)
            return None, meta, "broken"
        if not callable(getattr(mod, "scan", None)):
            return None, meta, "broken"
        with _LOCK:
            _MODULES[key] = mod
    return mod, meta, ""


def evaluate(module, candles: list, ctx: dict) -> dict:
    """Run the script JMAK wrote.  Never raises."""
    out = {"ok": False, "side": "", "confidence": None, "steps": [], "notes": "",
           "error": ""}
    if module is None:
        out["error"] = "no scanner script"
        return out
    try:
        res = module.scan(candles, ctx)
    except Exception as e:
        out["error"] = _last_error(e)
        return out
    verdict, problems = normalise(res)
    out.update(verdict)
    out["ok"] = True
    out["problems"] = problems
    return out


def reset_all() -> None:
    """Used by the tests and by the self-repair — wipes every built script."""
    with _LOCK:
        try:
            for f in os.listdir(base_dir()):
                if f.endswith(SCRIPT_SUFFIX) or f.endswith(".meta.json") or f == INDEX_NAME:
                    try:
                        os.remove(os.path.join(base_dir(), f))
                    except Exception:
                        pass
        except Exception:
            pass
        _MODULES.clear()
