"""
tradersbot.py — JMAK "Traders Bot" — the OFFLINE signal engine
==============================================================

This module powers the three *Traders Bot* modes:

  1. **Offline Signal Scanner**
     Scans the market for signals from the user's chosen strategy and shows
     them — with a step-by-step confirmation list — on a dashboard.
     Nothing is ever ordered.

  2. **Offline Scanner + Entry**
     The same scanner, but a signal that passes every check is also *executed*
     through the MetaTrader 5 MCP server, sized with the risk & target rules the
     user set in the Trading section.

  3. **Offline Scanner + AI Entry / Trade Management**
     The scanner only *finds* the signals; they are handed to the JMAK agent,
     who then scans, enters, monitors and manages the trade — and the user can
     talk to JMAK about it while the trade is open.

WHERE THE RULES COME FROM — JMAK WRITES THE SCANNER (``botscript.py``)
---------------------------------------------------------------------
The Traders Bot has **no rule engine, no built-in rule set and no strategy
compiler**.  The user writes the strategy in the Trading section; JMAK (the AI
agent) is then *asked* to write a small Python scanner script that implements
that exact strategy (``botscript.build_prompt()``).  JMAK's script is validated
(offline only: no network, no AI, no API token), stored in
``$JMAK_HOME/bot_scanners/`` and from then on this module simply imports it and
calls ``scan(candles, ctx)`` for every symbol on every scan.

So the AI is used **once — when the script is written**.  Scanning itself is
offline: no LLM, no API token, no network call.  The only two things the bot
talks to are

    * the MetaTrader 5 **MCP server** that JMAK already registers (preferred), or
    * a **local MetaTrader 5 connection** (``import MetaTrader5``, when the
      Python package is installed on this machine).

Nothing here changes how the existing desk / risk / strategy code computes
anything — it *reuses* it (``desk.risk()``, ``desk.sl_tp_for()``,
``desk.position_size()``, ``desk.check_order()``, ``desk.observe_tool()``).

Data lives in ``$JMAK_HOME`` (``~/.jmak`` by default) like every other JMAK
module, so a user profile / backup picks it up automatically:

    tradersbot.json           settings
    tradersbot_signals.json   the signal dashboard (latest 200)
    tradersbot_drawings.json  the user's own chart drawings
    bot_scanners/<id>.py      the scanner script JMAK wrote for that strategy
    bot_scanners/index.json   what JMAK built, when, and for which strategy
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import threading
import time
import uuid

import desk

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------
MODES = ("scanner", "entry", "ai")

MODE_LABELS = {
    "scanner": "Offline Signal Scanner",
    "entry": "Offline Scanner + Entry",
    "ai": "Offline Scanner + AI Entry / Trade Management",
}

MODE_HELP = {
    "scanner": "Finds and confirms signals only. Nothing is ordered — you read the "
               "dashboard and decide.",
    "entry": "Finds the same signals and, when every check passes, places the trade "
             "on MetaTrader 5 using your Risk & Target rules.",
    "ai": "Finds the signals, hands them to JMAK, and JMAK enters, monitors and "
          "manages the trade — you can chat with it while the trade is open.",
}

# There are NO built-in rule sets and NO strategy compiler here.  The rules the
# bot hunts for are the steps the user saved in the Trading section, implemented
# by the scanner script JMAK (the AI) writes — see ``botscript.py`` and
# ``scanner_for()`` below.  With no saved strategy, or before JMAK has written
# the script, the bot has nothing to hunt and says so.

NO_STRATEGY = (
    "No strategy to run. The Traders Bot has no built-in rules of its own — save your "
    "strategy in the Trading section (one condition per step, e.g. 'EMA20 is above "
    "EMA50'), then pick it in the Traders Bot settings and scan again."
)

# why the bot cannot scan yet (``botscript.load_for`` returns these codes)
NO_SCRIPT_HINT = ("Press “🤖 Ask JMAK to build the scanner script” in the Traders Bot → "
                  "Strategy & scan settings.")


def script_error(code: str) -> str:
    """A plain-English reason for ``botscript.load_for``'s refusal code."""
    if code == "no-strategy":
        return NO_STRATEGY
    if code == "broken":
        return ("JMAK's scanner script for this strategy could not be loaded — press "
                "“🤖 Ask JMAK to build the scanner script” to have JMAK write it again.")
    try:
        import botscript
        if code == "missing":
            return botscript.MISSING
        if code == "stale":
            return botscript.STALE
        if code == "failed":
            return botscript.FAILED
    except Exception:
        pass
    return "The Traders Bot cannot scan: " + (code or "no scanner script") + ". " + NO_SCRIPT_HINT

TIMEFRAMES = ("M1", "M5", "M15", "M30", "H1", "H4", "D1")

DEFAULTS = {
    "mode": "scanner",
    "enabled": False,
    "auto_scan": False,
    "scan_interval_seconds": 60,
    "timeframe": "M15",
    "confirm_timeframe": "M5",
    "candles": 220,
    "symbols": ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD"],
    "strategy_id": "",            # the user's strategy from the Trading section
    "strategy_name": "",          # filled in by the compiler (never a built-in rule)
    "min_confidence": 55,
    "min_rr": 1.5,
    "use_risk_rules": True,       # reuse the Risk & Target settings from the desk
    "auto_enter": False,          # mode 2: actually place the order
    "max_signals": 60,
    "chart_bars": 90,
}

_RANGE = {
    "scan_interval_seconds": (5, 3600),
    "candles": (60, 1000),
    "min_confidence": (0, 100),
    "min_rr": (0.0, 20.0),
    "max_signals": (5, 300),
    "chart_bars": (30, 300),
}

_LOCK = threading.RLock()
_SCAN_STATE = {"running": False, "started": 0.0, "scans": 0, "last_scan": 0.0,
               "last_error": "", "last_symbols": 0, "next_scan": 0.0, "thread": None,
               "stop": None}
_HARD_STOP = {"at": 0.0, "reason": ""}
_AI_STATE = {"running": False, "agent": "", "message": "", "started": 0.0}


# ---------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------
def home() -> str:
    return os.environ.get("JMAK_HOME") or os.path.expanduser("~/.jmak")


def state_path() -> str:
    return os.path.join(home(), "tradersbot.json")


def signals_path() -> str:
    return os.path.join(home(), "tradersbot_signals.json")


def drawings_path() -> str:
    return os.path.join(home(), "tradersbot_drawings.json")


# ---------------------------------------------------------------------------
# tiny helpers
# ---------------------------------------------------------------------------
def _num(v, default=0.0) -> float:
    try:
        f = float(v)
        if math.isnan(f) or math.isinf(f):
            return float(default)
        return f
    except Exception:
        return float(default)


def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _iso(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts or time.time()))


def _atomic_json(path: str, data) -> None:
    try:
        os.makedirs(home(), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
        os.replace(tmp, path)
    except Exception:
        pass


def _read_json(path: str):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# settings
# ---------------------------------------------------------------------------
def normalise(payload: dict | None, base: dict | None = None) -> dict:
    out = dict(DEFAULTS)
    if isinstance(base, dict):
        for k in DEFAULTS:
            if k in base:
                out[k] = base[k]
    payload = payload or {}
    for k, default in DEFAULTS.items():
        if k not in payload:
            continue
        v = payload[k]
        if k in ("enabled", "auto_scan", "use_risk_rules", "auto_enter"):
            out[k] = bool(v) if not isinstance(v, str) else \
                v.strip().lower() in ("1", "true", "yes", "on")
        elif k == "mode":
            s = str(v or "scanner").strip().lower()
            out[k] = s if s in MODES else "scanner"
        elif k == "timeframe" or k == "confirm_timeframe":
            s = str(v or "M15").strip().upper()
            out[k] = s if s in TIMEFRAMES else ("M15" if k == "timeframe" else "M5")
        elif k == "symbols":
            if isinstance(v, str):
                v = [x for x in v.replace(";", ",").split(",")]
            seen, clean = set(), []
            for s in (v or []):
                s = str(s or "").strip().upper()
                if s and s not in seen:
                    seen.add(s)
                    clean.append(s[:24])
            out[k] = clean[:60]
        elif k in ("strategy_id", "strategy_name"):
            out[k] = str(v or "").strip()[:120]
        elif k in _RANGE:
            lo, hi = _RANGE[k]
            n = _clamp(_num(v, default), lo, hi)
            out[k] = int(round(n)) if k in ("scan_interval_seconds", "candles",
                                            "max_signals", "chart_bars") else n
    return out


def settings() -> dict:
    return normalise(_read_json(state_path()) or {})


def save_settings(payload: dict) -> dict:
    with _LOCK:
        out = normalise(payload, settings())
        _atomic_json(state_path(), out)
    return out


# ---------------------------------------------------------------------------
# signals store
# ---------------------------------------------------------------------------
def read_signals(limit: int = 200) -> list:
    data = _read_json(signals_path())
    if not isinstance(data, list):
        return []
    return data[-max(1, int(limit or 200)):]


def _write_signals(rows: list) -> None:
    keep = int(settings().get("max_signals") or 60)
    _atomic_json(signals_path(), rows[-max(5, keep * 3):])


def clear_signals() -> int:
    n = len(read_signals(500))
    _atomic_json(signals_path(), [])
    return n


def upsert_signal(sig: dict) -> dict:
    """Insert or update one signal in the dashboard store."""
    with _LOCK:
        rows = read_signals(500)
        for i, r in enumerate(rows):
            if r.get("id") == sig.get("id"):
                rows[i] = {**r, **sig}
                _write_signals(rows)
                return rows[i]
        rows.append(sig)
        keep = int(settings().get("max_signals") or 60)
        if len(rows) > keep:
            rows = rows[-keep:]
        _write_signals(rows)
        return sig


def get_signal(sid: str):
    for r in read_signals(500):
        if r.get("id") == sid:
            return r
    return None


def delete_signal(sid: str) -> bool:
    """Remove one signal from the dashboard."""
    with _LOCK:
        rows = read_signals(500)
        keep = [r for r in rows if r.get("id") != sid]
        if len(keep) == len(rows):
            return False
        _write_signals(keep)
        return True


# ---------------------------------------------------------------------------
# user drawings (they are drawn on top of the signal chart)
# ---------------------------------------------------------------------------
def read_drawings() -> dict:
    d = _read_json(drawings_path())
    return d if isinstance(d, dict) else {}


def list_drawings(symbol: str = "") -> list:
    d = read_drawings()
    if symbol:
        return list(d.get(str(symbol).upper()) or [])
    out = []
    for k, v in d.items():
        for it in (v or []):
            out.append({**it, "symbol": k})
    return out


def add_drawing(payload: dict) -> dict:
    """Store one user drawing for a symbol: horizontal line, zone or trendline."""
    symbol = str(payload.get("symbol") or "").strip().upper()
    kind = str(payload.get("kind") or "hline").strip().lower()
    if kind not in ("hline", "zone", "trendline"):
        kind = "hline"
    price = _num(payload.get("price"), 0.0)
    price2 = _num(payload.get("price2"), 0.0)
    if price <= 0:
        raise ValueError("a price is required")
    rec = {
        "id": uuid.uuid4().hex[:10],
        "kind": kind,
        "price": price,
        "price2": price2 if price2 > 0 else price,
        "label": str(payload.get("label") or "").strip()[:60],
        "color": str(payload.get("color") or "#f0a020")[:16],
        "created": _iso(),
    }
    with _LOCK:
        d = read_drawings()
        d.setdefault(symbol, []).append(rec)
        d[symbol] = d[symbol][-60:]
        _atomic_json(drawings_path(), d)
    return {**rec, "symbol": symbol}


def delete_drawing(did: str) -> bool:
    with _LOCK:
        d = read_drawings()
        hit = False
        for k in list(d.keys()):
            keep = [x for x in (d[k] or []) if x.get("id") != did]
            if len(keep) != len(d[k] or []):
                hit = True
            d[k] = keep
        if hit:
            _atomic_json(drawings_path(), d)
        return hit


# ---------------------------------------------------------------------------
# market data — MetaTrader 5 MCP server, or a local MetaTrader5 connection
# ---------------------------------------------------------------------------
_CANDLE_KEYS = {
    "time": ("time", "date", "datetime", "timestamp", "time_utc", "t"),
    "open": ("open", "o", "bid_open", "open_price"),
    "high": ("high", "h", "bid_high", "high_price"),
    "low": ("low", "l", "bid_low", "low_price"),
    "close": ("close", "c", "bid_close", "close_price"),
    "volume": ("volume", "tick_volume", "vol", "v", "real_volume"),
}


def _pick(row: dict, field: str):
    for k in _CANDLE_KEYS[field]:
        for rk in row:
            if str(rk).strip().lower() == k:
                return row[rk]
    return None


def parse_candles(text) -> list:
    """Parse whatever the MetaTrader MCP server answered into candle dicts.

    Tolerant by design: CSV with a header (what the MT5 MCP server returns),
    CSV without a header, a list of dicts, or JSON.
    """
    if text is None:
        return []
    if isinstance(text, list):
        rows = [_normalise_row(r) for r in text if isinstance(r, (dict, list))]
        return [r for r in rows if r]
    s = str(text or "").strip()
    if not s:
        return []

    # JSON array?
    if s[0] in "[{":
        try:
            data = json.loads(s)
            if isinstance(data, dict):
                for k in ("candles", "data", "rates", "bars", "result"):
                    if isinstance(data.get(k), list):
                        data = data[k]
                        break
            if isinstance(data, list):
                out = [_normalise_row(r) for r in data if isinstance(r, (dict, list))]
                return [r for r in out if r]
        except Exception:
            pass

    out, header = [], None
    try:
        rd = csv.reader(io.StringIO(s))
        for raw in rd:
            cells = [c.strip() for c in raw]
            if not any(cells):
                continue
            if header is None:
                low = [c.lower() for c in cells]
                if any(k in low for k in _CANDLE_KEYS["open"]) and \
                   any(k in low for k in _CANDLE_KEYS["close"]):
                    header = low
                    continue
                # a leading unnamed index column (pandas to_csv)
                if cells and cells[0] == "" and any(k in low for k in _CANDLE_KEYS["close"]):
                    header = low[1:]
                    continue
            if header:
                row = {header[i]: cells[i] for i in range(min(len(header), len(cells)))}
                r = _normalise_row(row)
            else:
                r = _normalise_positional(cells)
            if r:
                out.append(r)
    except Exception:
        pass
    return out


def _normalise_positional(cells: list):
    """A row with no header — find the 4 prices in it."""
    nums, t = [], ""
    for c in cells:
        if not c:
            continue
        if not t and ("-" in c or ":" in c or c.replace(".", "").isdigit()):
            t = c if ("-" in c or ":" in c) else ""
        try:
            nums.append(float(c.replace(",", "")))
        except Exception:
            continue
    if len(nums) < 4:
        return None
    # time is usually the first numeric column (epoch seconds)
    if not t and len(nums) >= 5:
        t = str(nums[0])
        nums = nums[1:]
    o, h, l, c = nums[0], nums[1], nums[2], nums[3]
    return {"time": t, "open": o, "high": h, "low": l, "close": c,
            "volume": nums[4] if len(nums) > 4 else 0.0}


def _normalise_row(row) -> dict | None:
    if isinstance(row, list):
        return _normalise_positional([str(x) for x in row])
    if not isinstance(row, dict):
        return None
    o = _num(_pick(row, "open"), None)
    h = _num(_pick(row, "high"), None)
    l = _num(_pick(row, "low"), None)
    c = _num(_pick(row, "close"), None)
    if o is None or h is None or l is None or c is None:
        return None
    if not (o or h or l or c):
        return None
    t = _pick(row, "time")
    return {"time": str(t if t is not None else ""), "open": o, "high": h,
            "low": l, "close": c, "volume": _num(_pick(row, "volume"), 0.0)}


def local_mt5():
    """The local MetaTrader5 python module, when it is installed.  Else None."""
    try:
        import MetaTrader5 as mt5  # type: ignore
        return mt5
    except Exception:
        return None


def provider_name(mcp=None) -> str:
    """Which offline data source is being used right now."""
    try:
        if mcp is not None and desk._mt5_entry(mcp) is not None:
            return "metatrader-mcp"
    except Exception:
        pass
    if local_mt5() is not None:
        return "local-mt5"
    return "none"


def get_candles(mcp, symbol: str, timeframe: str, count: int = 220) -> tuple:
    """``(ok, candles, error)`` — MCP server first, then the local connection."""
    symbol = str(symbol or "").upper()
    timeframe = str(timeframe or "M15").upper()
    count = int(count or 220)

    if mcp is not None:
        ok, txt = desk.mcp_call(mcp, "get_candles_latest",
                                {"symbol_name": symbol, "timeframe": timeframe,
                                 "count": count}, timeout=45.0)
        if ok:
            candles = parse_candles(txt)
            if candles:
                return True, candles[-count:], ""

    mt5 = local_mt5()
    if mt5 is not None:
        try:
            tf = getattr(mt5, "TIMEFRAME_" + timeframe, None)
            if tf is not None:
                if not mt5.initialize():
                    return False, [], "local MetaTrader5 could not initialise"
                rates = mt5.copy_rates_from_pos(symbol, tf, 0, count)
                if rates is not None and len(rates):
                    return True, [{"time": str(r["time"]), "open": float(r["open"]),
                                   "high": float(r["high"]), "low": float(r["low"]),
                                   "close": float(r["close"]),
                                   "volume": float(r["tick_volume"])} for r in rates], ""
                return False, [], f"local MetaTrader5 returned no candles for {symbol}"
        except Exception as e:
            return False, [], f"local MetaTrader5: {type(e).__name__}: {e}"

    return False, [], "no MetaTrader 5 connection (MCP server not connected and the " \
                      "MetaTrader5 python package is not installed)"


def _parse_symbol_list(text) -> list:
    """Names out of whatever the MetaTrader MCP server answers with (one name per
    line, or CSV rows).  Tolerant on purpose — it never raises."""
    names, seen = [], set()
    for line in str(text or "").splitlines():
        line = line.strip().strip('"').strip("'")
        if not line:
            continue
        cells = [c.strip().strip('"').strip("'") for c in line.split(",")] if "," in line else [line]
        for c in cells:
            c = c.strip()
            if not c or len(c) > 32 or not any(ch.isalpha() for ch in c):
                continue
            # a header row ("Symbols:" / "instrument,name") is not an instrument
            label = c.rstrip(":").strip().upper()
            if label in ("SYMBOL", "SYMBOLS", "NAME", "TICKER", "INSTRUMENT", "INSTRUMENTS"):
                continue
            if c not in seen:
                seen.add(c)
                names.append(c)
            break
    return names


def broker_symbols(mcp=None, group: str = "") -> dict:
    """The instruments the broker offers — from the MetaTrader 5 MCP server, or the
    local MetaTrader5 connection.  Read-only, offline: it only asks MetaTrader for
    the list of symbols, it never places an order and never touches the internet."""
    names, source, err = [], "none", ""
    if mcp is not None:
        ok, txt = desk.mcp_call(mcp, "get_symbols", {"group": group} if group else {},
                                timeout=30.0)
        if not ok or not _parse_symbol_list(txt):
            ok, txt = desk.mcp_call(mcp, "get_all_symbols", {}, timeout=30.0)
        if ok:
            names = _parse_symbol_list(txt)
            if names:
                source = "metatrader-mcp"
        else:
            err = str(txt or "")[:200]
    if not names:
        mt5 = local_mt5()
        if mt5 is not None:
            try:
                if mt5.initialize():
                    rows = mt5.symbols_get() or []
                    names = [str(getattr(r, "name", "") or "") for r in rows]
                    names = [n for n in names if n]
                    if names:
                        source = "local-mt5"
            except Exception as e:
                err = f"local MetaTrader5: {type(e).__name__}: {e}"
    out, seen = [], set()
    for n in names:
        n = str(n or "").strip()
        if n and n not in seen:
            seen.add(n)
            out.append(n)
    out.sort(key=lambda x: x.upper())
    return {"ok": bool(out), "source": source, "symbols": out, "count": len(out),
            "error": ("" if out else (err or "no MetaTrader 5 connection"))}


def get_account(mcp) -> dict:
    """Equity / balance / open trades — via the MCP server or locally."""
    if mcp is not None:
        try:
            snap = desk.snapshot(mcp)
            if snap.get("ok"):
                return {"ok": True, "equity": snap.get("equity"),
                        "balance": snap.get("balance"),
                        "currency": snap.get("currency", ""),
                        "positions": snap.get("positions", 0), "source": "metatrader-mcp"}
        except Exception:
            pass
    mt5 = local_mt5()
    if mt5 is not None:
        try:
            if mt5.initialize():
                ai = mt5.account_info()
                if ai is not None:
                    return {"ok": True, "equity": float(ai.equity),
                            "balance": float(ai.balance),
                            "currency": str(getattr(ai, "currency", "")),
                            "positions": len(mt5.positions_get() or []),
                            "source": "local-mt5"}
        except Exception:
            pass
    return {"ok": False, "equity": None, "balance": None, "currency": "",
            "positions": 0, "source": "none"}


# ---------------------------------------------------------------------------
# indicators — plain, dependency-free maths
# ---------------------------------------------------------------------------
def ema(values: list, n: int) -> list:
    if not values or n <= 0:
        return []
    k = 2.0 / (n + 1.0)
    out = [float(values[0])]
    for v in values[1:]:
        out.append(out[-1] + k * (float(v) - out[-1]))
    return out


def sma(values: list, n: int) -> list:
    if not values or n <= 0:
        return []
    out, run = [], 0.0
    for i, v in enumerate(values):
        run += float(v)
        if i >= n:
            run -= float(values[i - n])
        out.append(run / min(i + 1, n))
    return out


def rsi(values: list, n: int = 14) -> list:
    if len(values) < 2:
        return [50.0] * len(values)
    out = [50.0]
    gains, losses = [], []
    avg_g = avg_l = 0.0
    for i in range(1, len(values)):
        d = float(values[i]) - float(values[i - 1])
        g, l = max(d, 0.0), max(-d, 0.0)
        gains.append(g)
        losses.append(l)
        if i <= n:
            avg_g = sum(gains) / len(gains)
            avg_l = sum(losses) / len(losses)
        else:
            avg_g = (avg_g * (n - 1) + g) / n
            avg_l = (avg_l * (n - 1) + l) / n
        if avg_l == 0:
            out.append(100.0 if avg_g > 0 else 50.0)
        else:
            rs = avg_g / avg_l
            out.append(100.0 - (100.0 / (1.0 + rs)))
    return out


def atr(candles: list, n: int = 14) -> float:
    if not candles:
        return 0.0
    trs = []
    prev_close = None
    for c in candles:
        h, l = float(c["high"]), float(c["low"])
        if prev_close is None:
            trs.append(h - l)
        else:
            trs.append(max(h - l, abs(h - prev_close), abs(l - prev_close)))
        prev_close = float(c["close"])
    window = trs[-n:] if len(trs) >= n else trs
    return sum(window) / len(window) if window else 0.0


def swing_points(candles: list, left: int = 2, right: int = 2) -> tuple:
    """(swing_highs, swing_lows) — each a list of (index, price)."""
    highs, lows = [], []
    n = len(candles)
    for i in range(left, n - right):
        h, l = float(candles[i]["high"]), float(candles[i]["low"])
        if all(h >= float(candles[j]["high"]) for j in range(i - left, i + right + 1) if j != i):
            highs.append((i, h))
        if all(l <= float(candles[j]["low"]) for j in range(i - left, i + right + 1) if j != i):
            lows.append((i, l))
    return highs, lows


def find_fvgs(candles: list) -> list:
    """Three-candle Fair Value Gaps.

    bullish → candles[i-2].high < candles[i].low  (gap is [high(i-2), low(i)])
    bearish → candles[i-2].low  > candles[i].high (gap is [high(i), low(i-2)])
    """
    out = []
    for i in range(2, len(candles)):
        a, c = candles[i - 2], candles[i]
        ah, al = float(a["high"]), float(a["low"])
        ch, cl = float(c["high"]), float(c["low"])
        if ah < cl:
            out.append({"index": i, "side": "BUY", "bottom": ah, "top": cl,
                        "mid": (ah + cl) / 2.0, "filled": _fvg_filled(candles, i, ah, cl, True)})
        elif al > ch:
            out.append({"index": i, "side": "SELL", "bottom": ch, "top": al,
                        "mid": (ch + al) / 2.0, "filled": _fvg_filled(candles, i, ch, al, False)})
    return out


def _fvg_filled(candles: list, i: int, bottom: float, top: float, bullish: bool) -> bool:
    """Has price already traded all the way back through the gap?"""
    for c in candles[i + 1:]:
        if bullish and float(c["low"]) <= bottom:
            return True
        if (not bullish) and float(c["high"]) >= top:
            return True
    return False


# ---------------------------------------------------------------------------
# the scanner — the script JMAK wrote for the USER'S strategy (botscript.py)
#
# There is no rule set and NO strategy compiler in this file.  Whatever the bot
# hunts for is decided by the scanner script JMAK (the AI) wrote for the steps
# the user saved in the Trading section: botscript.load_for() imports it and
# botscript.evaluate() runs it on the candles.
# ---------------------------------------------------------------------------
def resolve_strategy(cfg: dict | None = None):
    """The strategy the bot runs.

    Order: the strategy picked in the Traders Bot settings → the strategy that
    is active in the Trading section → the first saved strategy.  ``None`` when
    the user has not saved any strategy (then there are no rules at all).
    """
    cfg = cfg or settings()
    sid = str(cfg.get("strategy_id") or "")
    try:
        import strategy as _strategy
    except Exception:
        return None
    st = None
    try:
        if sid:
            st = _strategy.get_strategy(sid)
        if st is None:
            st = _strategy.get_active()
        if st is None:
            items = _strategy.list_strategies() or []
            st = items[0] if items else None
    except Exception:
        st = None
    return st


def scanner_for(cfg: dict | None = None):
    """``(module, strategy, meta, code)`` — the scanner script JMAK wrote.

    ``code`` is "" when the script is usable, otherwise the reason the bot
    cannot scan (``no-strategy`` · ``missing`` · ``stale`` · ``failed`` ·
    ``broken``) — see :func:`script_error`.
    """
    import botscript
    cfg = cfg or settings()
    st = resolve_strategy(cfg)
    if not st:
        return None, None, None, "no-strategy"
    mod, meta, code = botscript.load_for(st)
    return mod, st, meta, code


def _strategy_by_id(strategy_id: str = ""):
    try:
        import strategy as _strategy
        if strategy_id:
            st = _strategy.get_strategy(strategy_id)
            if st is not None:
                return st
        return resolve_strategy(settings())
    except Exception:
        return None


def script_status(strategy_id: str = "") -> dict:
    """What JMAK has built for a strategy — for the UI and the API."""
    import botscript
    return botscript.status(_strategy_by_id(strategy_id))


def script_view(strategy_id: str = "") -> dict:
    """The scanner script JMAK wrote for a strategy, plus its status (UI viewer)."""
    import botscript
    st = _strategy_by_id(strategy_id)
    info = botscript.status(st)
    return {"ok": True, "script": info,
            "source": botscript.source_of((st or {}).get("id", ""))}


def delete_script(strategy_id: str = "") -> dict:
    """Forget the scanner script JMAK wrote for a strategy."""
    import botscript
    st = _strategy_by_id(strategy_id)
    if not st:
        return {"ok": False, "error": NO_STRATEGY}
    return {"ok": True, "removed": botscript.remove(st.get("id", ""))}


def build_request(strategy_id: str = "", errors: list | None = None):
    """``(message, strategy)`` — the request that asks JMAK to write the scanner.

    This is the AI part: the message carries the user's exact strategy steps,
    the path to write the script to and the contract the script must honour.
    """
    import botscript
    st = _strategy_by_id(strategy_id)
    if st is None:
        return "", None
    return botscript.build_prompt(st, settings(), errors=errors), st


def strategy_brief(strategy: dict | None, meta: dict | None = None) -> str:
    """The user's strategy as plain text (used in the AI hand-over message)."""
    if not strategy:
        return "(the user has not saved a strategy yet — ask them for the conditions first)"
    import botscript
    steps = botscript.steps_of(strategy)
    lines = [f"strategy \u201c{strategy.get('name') or '(unnamed)'}\u201d — the user's own "
             f"steps, in order:"]
    lines += [f"  {i + 1}. {t}" for i, t in enumerate(steps)] or ["  (no steps)"]
    if meta and meta.get("built_at"):
        lines.append(f"  (JMAK's offline scanner script for it was built {meta['built_at']})")
    return "\n".join(lines)


def _confirm_timeframe(mcp, symbol: str, cfg: dict, script=None) -> dict:
    """Run JMAK's scanner script on the confirmation timeframe as well.

    Nothing is hard-coded: the very same script is called on the lower timeframe
    and the side it points to must match the main timeframe.
    """
    ctf = str(cfg.get("confirm_timeframe") or "").upper()
    if not ctf or ctf == str(cfg.get("timeframe") or "").upper():
        return {"ok": True, "detail": "same timeframe — no separate confirmation needed",
                "side": ""}
    if script is None:
        return {"ok": False, "side": "", "detail": f"{ctf}: the scanner script is not loaded"}
    import botscript
    ok, candles, err = get_candles(mcp, symbol, ctf, 200)
    if not ok or len(candles) < 60:
        return {"ok": False, "detail": f"{ctf}: {err or 'no candles'}", "side": ""}
    v = botscript.evaluate(script, candles, botscript.make_ctx(symbol, ctf, cfg))
    if not v.get("ok"):
        return {"ok": False, "side": "",
                "detail": f"{ctf}: the scanner script failed — {v.get('error')}"}
    side = str(v.get("side") or "")
    if not side:
        return {"ok": False, "side": "",
                "detail": f"{ctf}: the script gives no signal on this timeframe"}
    return {"ok": True, "side": side,
            "detail": f"{ctf}: the same script points {side} on this timeframe too"}


# ---------------------------------------------------------------------------
# signal construction
# ---------------------------------------------------------------------------
def _levels(side: str, price: float, candles: list, cfg: dict) -> dict:
    """Entry / stop-loss / take-profit for a signal.

    Uses the Risk & Target rules from the Trading section when the user asked
    for it (``use_risk_rules``) — the same maths the desk enforces.
    """
    a = atr(candles, 14) or price * 0.002
    risk_rules = desk.risk()
    if cfg.get("use_risk_rules", True):
        sl, tp = desk.sl_tp_for(side, price, risk_rules)
        src = "Trading section risk rules"
    else:
        dist = a * 1.6
        if side == "BUY":
            sl, tp = price - dist, price + dist * float(cfg.get("min_rr") or 1.5)
        else:
            sl, tp = price + dist, price - dist * float(cfg.get("min_rr") or 1.5)
        src = "ATR × 1.6 (automatic)"
    sl_d = abs(price - sl)
    tp_d = abs(tp - price)
    rr = round(tp_d / sl_d, 2) if sl_d > 0 else 0.0
    return {"entry": price, "sl": sl, "tp": tp, "rr": rr,
            "sl_dist": sl_d, "tp_dist": tp_d, "atr": a, "source": src}


def build_signal(symbol: str, timeframe: str, candles: list, cfg: dict,
                 confirm: dict | None = None, script=None, verdict: dict | None = None,
                 strategy: dict | None = None, meta: dict | None = None) -> dict | None:
    """Run JMAK's scanner script — the user's strategy — on these candles.

    Returns ``None`` when the strategy is not giving a trade right now.  Every
    check on the signal is a step the user wrote and JMAK implemented in the
    script: there is no built-in rule and no score weighting here — a step
    either passes or it does not.
    """
    import botscript
    cfg = normalise(cfg)
    if len(candles) < 60:
        return None
    if script is None:
        script, strategy, meta, _code = scanner_for(cfg)
        if script is None:
            return None
    if verdict is None:
        verdict = botscript.evaluate(script, candles,
                                     botscript.make_ctx(symbol, timeframe, cfg))
    if not verdict.get("ok"):
        return None                                   # the script itself failed
    side = str(verdict.get("side") or "").upper()
    if side not in ("BUY", "SELL"):
        return None                                   # the strategy says: no trade

    steps_in = [dict(x) for x in (verdict.get("steps") or [])]
    if not steps_in:
        return None                                   # nothing to confirm with
    total = len(steps_in)
    agreeing = [x for x in steps_in if x.get("ok")]
    confidence = verdict.get("confidence")
    if confidence is None:
        confidence = int(round(100.0 * len(agreeing) / total)) if total else 0
    confidence = int(confidence)
    if confidence < int(cfg.get("min_confidence") or 0):
        return None

    price = float(candles[-1]["close"])
    lv = _levels(side, price, candles, cfg)
    if lv["rr"] < float(cfg.get("min_rr") or 0):
        return None

    # ── the step-by-step confirmation list shown on the dashboard ──────────
    # the script's own steps — i.e. the user's own strategy, word for word
    steps = steps_in
    if confirm is not None:
        cok = bool(confirm.get("ok")) and (not confirm.get("side") or confirm["side"] == side)
        steps.append({"name": f"JMAK's scanner on {cfg.get('confirm_timeframe') or 'M5'}",
                      "ok": cok, "side": confirm.get("side", ""),
                      "detail": confirm.get("detail") or ""})
    steps.append({"name": "Reward is big enough", "ok": lv["rr"] >= float(cfg.get("min_rr") or 0),
                  "side": side,
                  "detail": f"R:R {lv['rr']:.2f} (minimum {float(cfg.get('min_rr') or 0):.1f}) — "
                            f"risk {lv['sl_dist']:.5f} to make {lv['tp_dist']:.5f}"})

    passed = sum(1 for x in steps if x["ok"])
    meta = meta or {}
    strat_name = (meta.get("strategy_name") or (strategy or {}).get("name")
                  or cfg.get("strategy_name") or "")
    strat_id = meta.get("strategy_id") or (strategy or {}).get("id", "")
    strat_steps = len(botscript.steps_of(strategy)) if strategy else total
    return {
        "id": uuid.uuid4().hex[:12],
        "symbol": symbol.upper(),
        "side": side,
        "timeframe": timeframe.upper(),
        "confirm_timeframe": cfg.get("confirm_timeframe", ""),
        "strategy": strat_name,
        "strategy_id": strat_id,
        "rules_compiled": total,
        "rules_total": strat_steps or total,
        "strategy_hash": meta.get("hash", ""),
        "script_built_at": meta.get("built_at", ""),
        "script_agent": meta.get("agent", ""),
        "mode": cfg.get("mode", "scanner"),
        "price": price,
        "entry": lv["entry"], "sl": lv["sl"], "tp": lv["tp"], "rr": lv["rr"],
        "atr": lv["atr"], "level_source": lv["source"],
        "confidence": confidence,
        "score": len(agreeing), "max_score": total,
        "steps": steps, "steps_passed": passed, "steps_total": len(steps),
        "reasons": [x.get("detail") for x in agreeing if x.get("detail")],
        "created": _iso(), "ts": time.time(),
        "status": "watching",
        "source": "traders-bot (offline · JMAK scanner script)",
        "candles": _slim(candles, int(cfg.get("chart_bars") or 90)),
        "chart": {"fvgs": [], "swings_high": [], "swings_low": []},
    }


def _slim(candles: list, bars: int = 90) -> list:
    """Compact copy of the candles kept with the signal so the chart can be
    drawn even when MetaTrader is offline."""
    keep = candles[-max(20, bars):]
    out = []
    for c in keep:
        out.append({"t": str(c.get("time", ""))[:19], "o": round(_num(c["open"]), 6),
                    "h": round(_num(c["high"]), 6), "l": round(_num(c["low"]), 6),
                    "c": round(_num(c["close"]), 6)})
    return out


def _slim_candles(slim_rows: list) -> list:
    """Turn the stored compact rows back into candle dicts (for the chart)."""
    return [{"time": r.get("t", ""), "open": _num(r["o"]), "high": _num(r["h"]),
             "low": _num(r["l"]), "close": _num(r["c"]), "volume": 0.0}
            for r in (slim_rows or [])]


def _signal_extras(sig: dict, candles: list) -> dict:
    """Swing points + FVGs for the chart overlay — indices are relative to the
    candles that are actually stored with the signal."""
    n = len(candles or [])
    if n < 5:
        return {"swings_high": [], "swings_low": [], "fvgs": []}
    highs, lows = swing_points(candles, 2, 2)
    fvgs = [f for f in find_fvgs(candles) if f["index"] >= n - 40 and not f["filled"]]
    clamp = lambda i: max(0, min(n - 1, int(i)))
    return {"swings_high": [[clamp(i), round(p, 6)] for i, p in highs[-8:]],
            "swings_low": [[clamp(i), round(p, 6)] for i, p in lows[-8:]],
            "fvgs": [{"side": f["side"], "bottom": round(f["bottom"], 6),
                      "top": round(f["top"], 6), "index": clamp(f["index"])}
                     for f in fvgs[-4:]]}


# ---------------------------------------------------------------------------
# scanning
# ---------------------------------------------------------------------------
def scan_symbol(mcp, symbol: str, cfg: dict, script=None, strategy: dict | None = None,
                meta: dict | None = None) -> tuple:
    """``(signal_or_None, info)`` for one symbol — JMAK's scanner script is the rule."""
    import botscript
    tf = cfg.get("timeframe", "M15")
    ok, candles, err = get_candles(mcp, symbol, tf, int(cfg.get("candles") or 220))
    if not ok or len(candles) < 60:
        return None, {"symbol": symbol, "ok": False, "error": err or "not enough candles"}
    if script is None:
        script, strategy, meta, code = scanner_for(cfg)
        if script is None:
            return None, {"symbol": symbol, "ok": False, "error": script_error(code)}
    verdict = botscript.evaluate(script, candles, botscript.make_ctx(symbol, tf, cfg))
    if not verdict.get("ok"):
        return None, {"symbol": symbol, "ok": False,
                      "error": f"JMAK's scanner script failed: {verdict.get('error')}"}
    confirm = _confirm_timeframe(mcp, symbol, cfg, script)
    sig = build_signal(symbol, tf, candles, cfg, confirm=confirm, script=script,
                       verdict=verdict, strategy=strategy, meta=meta)
    if not sig:
        return None, {"symbol": symbol, "ok": True, "error": "",
                      "detail": "no confirmed setup"}
    # the chart is drawn from the candles stored WITH the signal, so the
    # helper indices must be relative to those (they are a suffix of the list)
    sig["chart"] = _signal_extras(sig, _slim_candles(sig.get("candles") or []))
    return sig, {"symbol": symbol, "ok": True, "error": "", "detail": sig["side"]}


def scan(mcp, cfg: dict | None = None, symbols: list | None = None) -> dict:
    """Run one full offline scan over the watchlist.  Never raises."""
    cfg = normalise(cfg) if cfg else settings()
    syms = [str(s).upper() for s in (symbols or cfg.get("symbols") or []) if str(s).strip()]
    res = {"ok": True, "at": _iso(), "ts": time.time(), "symbols": len(syms),
           "found": [], "skipped": [], "errors": [], "provider": provider_name(mcp)}
    if not syms:
        res["ok"] = False
        res["errors"].append("no symbols in the watchlist — add at least one symbol")
        return res

    # the ONLY source of rules: the scanner script JMAK wrote for the strategy
    # the user saved in the Trading section.  No strategy — or no script yet —
    # and there is nothing to scan for.
    import botscript
    script, st, meta, code = scanner_for(cfg)
    res["strategy"] = {"id": (st or {}).get("id", ""), "name": (st or {}).get("name", ""),
                       "steps": len(botscript.steps_of(st)) if st else 0}
    res["script"] = {"state": ("ready" if script is not None else code),
                     "built_at": (meta or {}).get("built_at", ""),
                     "agent": (meta or {}).get("agent", ""),
                     "hash": (meta or {}).get("hash", "")}
    if not st:
        res["ok"] = False
        res["errors"].append(NO_STRATEGY)
        _SCAN_STATE["last_error"] = NO_STRATEGY
        return res
    if script is None:
        why = script_error(code)
        res["ok"] = False
        res["errors"].append(why)
        _SCAN_STATE["last_error"] = why
        return res

    for s in syms:
        try:
            sig, info = scan_symbol(mcp, s, cfg, script, st, meta)
            if sig:
                upsert_signal(sig)
                res["found"].append({"id": sig["id"], "symbol": sig["symbol"],
                                     "side": sig["side"], "confidence": sig["confidence"],
                                     "rr": sig["rr"], "entry": sig["entry"],
                                     "sl": sig["sl"], "tp": sig["tp"]})
            else:
                if not info.get("ok"):
                    res["errors"].append(f"{s}: {info.get('error')}")
                res["skipped"].append({"symbol": s, "detail": info.get("detail", "")})
        except Exception as e:                                    # never kill a scan
            res["errors"].append(f"{s}: {type(e).__name__}: {e}")
    _SCAN_STATE["scans"] += 1
    _SCAN_STATE["last_scan"] = time.time()
    _SCAN_STATE["last_symbols"] = len(syms)
    _SCAN_STATE["last_error"] = "; ".join(res["errors"][:3])
    return res


# ---------------------------------------------------------------------------
# MODE 2 — execute the trade (offline: MT5 MCP / local connection only)
# ---------------------------------------------------------------------------
def enter(mcp, sig: dict, cfg: dict | None = None) -> dict:
    """Place the trade for one signal, obeying the Risk & Target rules.

    Returns a dict; ``ok`` is True only when MetaTrader answered that the
    order was accepted.
    """
    cfg = normalise(cfg) if cfg else settings()
    if not sig:
        return {"ok": False, "error": "no signal"}
    if str(sig.get("status")) == "entered":
        return {"ok": False, "error": "this signal was already traded"}

    r = desk.risk()
    side = str(sig.get("side") or "").upper()
    symbol = str(sig.get("symbol") or "").upper()
    entry_px = _num(sig.get("entry"), 0.0)
    sl = _num(sig.get("sl"), 0.0)
    tp = _num(sig.get("tp"), 0.0)

    acct = get_account(mcp)
    equity = _num(acct.get("equity"), 0.0)
    volume = desk.position_size(equity, entry_px, sl, symbol, r) if equity else 0.0
    if volume <= 0:
        return {"ok": False, "error": "could not size the trade — no equity available "
                                      "from MetaTrader (or the lot came out as 0.00)"}

    args = {"symbol": symbol, "volume": volume, "type": side}
    ok, why = desk.check_order("mcp_place_market_order", args, mcp)
    if not ok:
        upsert_signal({"id": sig["id"], "status": "refused", "entered_at": _iso(),
                       "entry_note": why, "volume": volume})
        return {"ok": False, "error": why, "volume": volume}

    ok2, txt = desk.mcp_call(mcp, "place_market_order", args, timeout=60.0)
    rec = desk.observe_tool("mcp_place_market_order", args, ok2, txt) or {}
    ticket = rec.get("ticket")

    if not ok2:
        upsert_signal({"id": sig["id"], "status": "refused", "entered_at": _iso(),
                       "entry_note": str(txt)[:300], "volume": volume})
        return {"ok": False, "error": str(txt)[:300] or "MetaTrader refused the order",
                "volume": volume, "ticket": ticket}

    # attach the stop loss / take profit to the market order
    note = ""
    if ticket and sl and tp:
        ok3, txt3 = desk.mcp_call(mcp, "modify_position",
                                  {"id": ticket, "stop_loss": sl, "take_profit": tp},
                                  timeout=45.0)
        note = "SL/TP attached" if ok3 else f"order placed but SL/TP failed: {str(txt3)[:160]}"

    upsert_signal({"id": sig["id"], "status": "entered", "entered_at": _iso(),
                   "ticket": ticket, "volume": volume, "entry_note": note or "order accepted"})
    return {"ok": True, "ticket": ticket, "volume": volume, "note": note,
            "signal_id": sig["id"], "symbol": symbol, "side": side,
            "sl": sl, "tp": tp}


def enter_all(mcp, cfg: dict | None = None) -> dict:
    """Trade every 'ready' signal on the dashboard that has not been entered."""
    cfg = normalise(cfg) if cfg else settings()
    out = {"ok": True, "done": [], "failed": []}
    for s in read_signals(500):
        if s.get("status") != "watching":
            continue
        if not all(st.get("ok") for st in (s.get("steps") or [])):
            continue
        r = enter(mcp, s, cfg)
        if r.get("ok"):
            out["done"].append({"id": s["id"], "symbol": s.get("symbol"),
                                "ticket": r.get("ticket"), "volume": r.get("volume")})
        else:
            out["failed"].append({"id": s["id"], "symbol": s.get("symbol"),
                                  "error": r.get("error")})
    return out


# ---------------------------------------------------------------------------
# MODE 3 — the message that is handed to the JMAK agent
# ---------------------------------------------------------------------------
def ai_message(sig: dict | None = None, cfg: dict | None = None) -> str:
    """The instruction JMAK gets for an AI-managed signal (mode 3)."""
    cfg = normalise(cfg) if cfg else settings()
    r = desk.risk()
    head = (
        "TRADERS BOT — OFFLINE SCANNER + AI ENTRY / TRADE MANAGEMENT.\n"
        "The offline scanner (no AI, no API tokens) has already found and "
        "confirmed the setup below.  Your job is the professional part: "
        "re-check it on the live market, enter the trade, then manage it like "
        "a professional trader.\n\n"
    )
    if sig:
        steps = "\n".join(
            f"  {'✔' if s.get('ok') else '✘'} {s.get('name')} — {s.get('detail')}"
            for s in (sig.get("steps") or []))
        body = (
            f"SIGNAL\n"
            f"  symbol            : {sig.get('symbol')}\n"
            f"  side              : {sig.get('side')}\n"
            f"  timeframe         : {sig.get('timeframe')}  "
            f"(confirm {sig.get('confirm_timeframe')})\n"
            f"  your strategy     : {sig.get('strategy') or '(unnamed)'}"
            f"  ({sig.get('rules_compiled')}/{sig.get('rules_total')} steps in JMAK's "
            f"scanner script)\n"
            f"  scanner price     : {sig.get('price')}\n"
            f"  scanner entry     : {sig.get('entry')}\n"
            f"  scanner stop loss : {sig.get('sl')}\n"
            f"  scanner take profit: {sig.get('tp')}\n"
            f"  reward:risk       : {sig.get('rr')}\n"
            f"  confidence        : {sig.get('confidence')}%\n"
            f"  scanner checks    :\n{steps}\n\n"
            f"SIGNAL ID: {sig.get('id')}\n\n"
        )
    else:
        body = ("NO SPECIFIC SIGNAL WAS HANDED OVER — scan the market yourself with "
                "the user's strategy below and pick the best setup.\n\n")

    risk_block = desk.risk_summary(r) if hasattr(desk, "risk_summary") else ""
    strategy_block = "(the user has not saved a strategy yet — ask them for the conditions first)"
    try:
        _script, _st, _meta, _code = scanner_for(cfg)
        strategy_block = strategy_brief(_st, _meta)
        if _st is not None and _script is None:
            strategy_block += ("\n  (JMAK has not written the offline scanner script for it "
                               "yet — the Traders Bot cannot scan until you do)")
    except Exception:
        pass
    trail = (
        f"YOUR TASK\n"
        f"1. Look at the live market for {sig.get('symbol') if sig else 'the watchlist'} "
        f"and confirm the setup is still valid (candles, spread, session).\n"
        f"2. If it is still valid, enter the trade with MetaTrader 5 and attach the "
        f"stop loss and take profit.\n"
        f"3. Every order must obey the RISK RULES below — the terminal refuses an "
        f"order that breaks one.\n"
        f"4. While the trade is open, monitor it and manage it: move the stop to "
        f"break-even when the trade is in profit, trail it, and close early if the "
        f"reason for the trade is gone.\n"
        f"5. Report back in plain English: what you entered, why, where the stop and "
        f"target are, and what you will watch next.\n"
        f"6. The user may write to you while the trade is open — answer clearly and "
        f"keep managing.\n\n"
        f"THE USER'S STRATEGY (the only rule set the Traders Bot runs — there are no "
        f"built-in rules):\n{strategy_block}\n"
        f"WATCHLIST: {', '.join(cfg.get('symbols') or [])}\n"
        f"TIMEFRAME: {cfg.get('timeframe')} (confirm on {cfg.get('confirm_timeframe')})\n\n"
        f"{risk_block}\n"
    )
    return head + body + trail


# ---------------------------------------------------------------------------
# auto-scan background thread
# ---------------------------------------------------------------------------
def _scan_loop(mcp, stop_ev: threading.Event):
    while not stop_ev.is_set():
        try:
            cfg = settings()
            res = scan(mcp, cfg)
            cfg2 = settings()
            if cfg2.get("mode") == "entry" and cfg2.get("auto_enter") and res.get("found"):
                enter_all(mcp, cfg2)
        except Exception as e:
            _SCAN_STATE["last_error"] = f"{type(e).__name__}: {e}"
        wait = int(settings().get("scan_interval_seconds") or 60)
        _SCAN_STATE["next_scan"] = time.time() + wait
        if stop_ev.wait(wait):
            break
    _SCAN_STATE["running"] = False


def start_auto_scan(mcp) -> dict:
    with _LOCK:
        if _SCAN_STATE["running"] and _SCAN_STATE.get("thread") and \
                _SCAN_STATE["thread"].is_alive():
            return {"ok": True, "already": True}
        ev = threading.Event()
        _SCAN_STATE["stop"] = ev
        t = threading.Thread(target=_scan_loop, args=(mcp, ev), daemon=True,
                             name="tradersbot-scan")
        _SCAN_STATE["thread"] = t
        _SCAN_STATE["running"] = True
        _SCAN_STATE["started"] = time.time()
        _SCAN_STATE["next_scan"] = time.time()
        t.start()
    save_settings({**settings(), "auto_scan": True, "enabled": True})
    return {"ok": True}


def stop_auto_scan() -> dict:
    ev = _SCAN_STATE.get("stop")
    if ev is not None:
        try:
            ev.set()
        except Exception:
            pass
    _SCAN_STATE["running"] = False
    _SCAN_STATE["thread"] = None
    try:
        save_settings({**settings(), "auto_scan": False})
    except Exception:
        pass
    return {"ok": True}


def hard_stop(reason: str = "hard stop") -> dict:
    """Kill everything the Traders Bot is doing, right now."""
    stop_auto_scan()
    _HARD_STOP["at"] = time.time()
    _HARD_STOP["reason"] = reason
    _AI_STATE["running"] = False
    stopped = 0
    for s in read_signals(500):
        if s.get("status") == "watching":
            upsert_signal({"id": s["id"], "status": "stopped",
                           "entry_note": f"stopped by the user ({reason})"})
            stopped += 1
    return {"ok": True, "stopped_signals": stopped, "reason": reason}


def scanner_state() -> dict:
    st = dict(_SCAN_STATE)
    st.pop("thread", None)
    st.pop("stop", None)
    st["hard_stop"] = dict(_HARD_STOP)
    st["ai"] = dict(_AI_STATE)
    st["build"] = build_state()
    st["provider"] = provider_name(None)
    return st


def set_ai_state(**kw) -> dict:
    _AI_STATE.update(kw)
    return dict(_AI_STATE)


# ---------------------------------------------------------------------------
# chart image — drawn with Pillow so it works with no browser library at all
# ---------------------------------------------------------------------------
def chart_png(sig: dict, theme: str = "dark") -> bytes | None:
    """Render the signal's entry chart to a PNG.  Returns the bytes, or None."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        return None

    rows = sig.get("candles") or []
    if not rows or len(rows) < 5:
        return None

    W, H = 1040, 580
    PAD_L, PAD_R, PAD_T, PAD_B = 12, 96, 46, 34
    plot_w = W - PAD_L - PAD_R
    plot_h = H - PAD_T - PAD_B

    if theme == "light":
        bg, grid, txt, dim = (250, 250, 252), (228, 230, 238), (24, 24, 28), (120, 124, 136)
    else:
        bg, grid, txt, dim = (26, 26, 28), (52, 52, 58), (236, 236, 240), (150, 150, 160)

    img = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(img)

    try:
        font = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial.ttf", 12)
        font_b = ImageFont.truetype("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 14)
    except Exception:
        try:
            font = ImageFont.load_default()
            font_b = font
        except Exception:
            font = font_b = None

    highs = [_num(r["h"]) for r in rows]
    lows = [_num(r["l"]) for r in rows]
    extra = [v for v in (_num(sig.get("entry")), _num(sig.get("sl")), _num(sig.get("tp"))) if v > 0]
    for dr in list_drawings(sig.get("symbol", "")):
        for k in ("price", "price2"):
            v = _num(dr.get(k))
            if v > 0:
                extra.append(v)
    hi = max(highs + extra) if (highs or extra) else 1.0
    lo = min(lows + extra) if (lows or extra) else 0.0
    if hi <= lo:
        hi = lo + (abs(lo) * 0.01 or 1.0)
    span = hi - lo
    hi += span * 0.06
    lo -= span * 0.06
    if hi <= lo:
        hi = lo + 1e-6

    def Y(p):
        return PAD_T + (hi - p) / (hi - lo) * plot_h

    n = len(rows)
    step = plot_w / float(max(1, n))
    bw = max(2.0, min(14.0, step * 0.62))

    def X(i):
        return PAD_L + (i + 0.5) * step

    # ── grid + price axis ──────────────────────────────────────────────────
    for k in range(6):
        p = lo + (hi - lo) * k / 5.0
        y = Y(p)
        d.line([(PAD_L, y), (PAD_L + plot_w, y)], fill=grid)
        if font:
            d.text((PAD_L + plot_w + 6, y - 6), f"{p:.5f}" if p < 500 else f"{p:.2f}",
                   fill=dim, font=font)

    # ── user drawings (zones first, then lines) ────────────────────────────
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    for dr in list_drawings(sig.get("symbol", "")):
        col = _hex(dr.get("color") or "#f0a020")
        if dr.get("kind") == "zone":
            y1, y2 = Y(_num(dr["price"])), Y(_num(dr["price2"]))
            od.rectangle([PAD_L, min(y1, y2), PAD_L + plot_w, max(y1, y2)],
                         fill=col + (52,), outline=col + (170,))
        elif dr.get("kind") == "trendline":
            y1, y2 = Y(_num(dr["price"])), Y(_num(dr["price2"]))
            od.line([(PAD_L, y1), (PAD_L + plot_w, y2)], fill=col + (235,), width=2)
        else:
            y = Y(_num(dr["price"]))
            _dash(od, PAD_L, PAD_L + plot_w, y, col + (245,), 3)
        if dr.get("label") and font:
            y = Y(_num(dr["price"]))
            d.text((PAD_L + 6, y - 15), str(dr["label"])[:40], fill=col, font=font)

    # ── FVG zones left behind by the scanner ───────────────────────────────
    for f in ((sig.get("chart") or {}).get("fvgs") or []):
        y1, y2 = Y(_num(f.get("top"))), Y(_num(f.get("bottom")))
        c = (16, 163, 127) if f.get("side") == "BUY" else (239, 68, 68)
        i0 = max(0, min(n - 1, int(f.get("index", 0)) - 1))
        x0 = min(PAD_L + plot_w - 4, PAD_L + i0 * step)
        x1 = max(x0 + 1, PAD_L + plot_w)
        ylo, yhi = min(y1, y2), max(y1, y2)
        if yhi - ylo < 1:
            yhi = ylo + 1
        od.rectangle([x0, ylo, x1, yhi], fill=c + (40,), outline=c + (130,))

    # ── entry / stop / target ──────────────────────────────────────────────
    lv = [("ENTRY", _num(sig.get("entry")), (77, 107, 254)),
          ("STOP", _num(sig.get("sl")), (239, 68, 68)),
          ("TARGET", _num(sig.get("tp")), (16, 163, 127))]
    for label, price, col in lv:
        if price <= 0:
            continue
        y = Y(price)
        _dash(od, PAD_L, PAD_L + plot_w, y, col + (255,), 8)
        if font_b:
            d.text((PAD_L + plot_w + 6, y - 8), label, fill=col, font=font)

    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    d = ImageDraw.Draw(img)

    # ── candles ────────────────────────────────────────────────────────────
    for i, r in enumerate(rows):
        o, h, l, c = _num(r["o"]), _num(r["h"]), _num(r["l"]), _num(r["c"])
        up = c >= o
        col = (16, 163, 127) if up else (239, 68, 68)
        x = X(i)
        d.line([(x, Y(h)), (x, Y(l))], fill=col, width=1)
        y1, y2 = Y(max(o, c)), Y(min(o, c))
        if y2 - y1 < 1:
            y2 = y1 + 1
        d.rectangle([x - bw / 2, y1, x + bw / 2, y2],
                    fill=col if up else col, outline=col)

    # ── swing markers ──────────────────────────────────────────────────────
    for i, p in ((sig.get("chart") or {}).get("swings_high") or []):
        if 0 <= int(i) < n:
            d.ellipse([X(int(i)) - 3, Y(_num(p)) - 6, X(int(i)) + 3, Y(_num(p))],
                      outline=(240, 160, 32))
    for i, p in ((sig.get("chart") or {}).get("swings_low") or []):
        if 0 <= int(i) < n:
            d.ellipse([X(int(i)) - 3, Y(_num(p)), X(int(i)) + 3, Y(_num(p)) + 6],
                      outline=(240, 160, 32))

    # ── header + footer ────────────────────────────────────────────────────
    side = str(sig.get("side") or "")
    col = (16, 163, 127) if side == "BUY" else (239, 68, 68)
    if font_b:
        d.text((PAD_L, 12), f"{sig.get('symbol')}  ·  {side}  ·  {sig.get('timeframe')}",
               fill=col, font=font_b)
        d.text((PAD_L + 6, H - 24),
               f"confidence {sig.get('confidence', 0)}%   R:R {sig.get('rr', 0)}   "
               f"{(sig.get('strategy') or '')[:28]}   {sig.get('created', '')}   "
               f"entry {_num(sig.get('entry')):.5f}  stop {_num(sig.get('sl')):.5f}  "
               f"target {_num(sig.get('tp')):.5f}",
               fill=dim, font=font)
    if font:
        first, last = rows[0].get("t", ""), rows[-1].get("t", "")
        d.text((PAD_L, H - 40), str(first)[:16], fill=dim, font=font)
        w = d.textlength(str(last)[:16], font=font) if hasattr(d, "textlength") else 90
        d.text((PAD_L + plot_w - w, H - 40), str(last)[:16], fill=dim, font=font)
        drawn = list_drawings(sig.get("symbol", ""))
        if drawn:
            d.text((PAD_L + 6, 30), f"+ {len(drawn)} of your drawings", fill=(240, 160, 32),
                   font=font)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _hex(c: str) -> tuple:
    s = str(c or "#f0a020").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except Exception:
        return (240, 160, 32)


def _dash(draw, x0, x1, y, color, width=2, dash=9, gap=6):
    x = x0
    while x < x1:
        draw.line([(x, y), (min(x + dash, x1), y)], fill=color, width=width)
        x += dash + gap


# ---------------------------------------------------------------------------
# the dashboard payload
# ---------------------------------------------------------------------------
def status_dict(mcp=None) -> dict:
    cfg = settings()
    sigs = read_signals(200)
    for s in sigs:
        if not s.get("steps_total"):
            st = s.get("steps") or []
            s["steps_total"] = len(st)
            s["steps_passed"] = sum(1 for x in st if x.get("ok"))
    counts = {}
    for s in sigs:
        counts[s.get("status") or "watching"] = counts.get(s.get("status") or "watching", 0) + 1
    strategies = []
    try:
        for st in _strategy_list():
            strategies.append({"id": st.get("id", ""), "name": st.get("name", ""),
                               "steps": len(st.get("steps") or [])})
    except Exception:
        pass
    # what JMAK has built for the strategy the bot runs: the scanner script it
    # wrote, when, for which version of the strategy — the UI shows all of it
    import botscript
    try:
        active_strategy = resolve_strategy(cfg)
    except Exception:
        active_strategy = None
    try:
        script = botscript.status(active_strategy)
    except Exception as e:
        script = {"state": "error", "message": f"{type(e).__name__}: {e}", "ready": False}
    return {
        "ok": True,
        "settings": cfg,
        "modes": [{"id": m, "label": MODE_LABELS[m], "help": MODE_HELP[m]} for m in MODES],
        "timeframes": list(TIMEFRAMES),
        "signals": sigs,
        "counts": counts,
        "strategies": strategies,
        "script": script,
        "script_build": build_state(),
        "active_strategy": ({"id": active_strategy.get("id", ""),
                             "name": active_strategy.get("name", "")}
                            if active_strategy else None),
        "has_strategy": bool(active_strategy),
        "scanner": scanner_state(),
        "account": get_account(mcp) if mcp is not None else {"ok": False, "source": "none"},
        "mt5": _mt5_status(),
        "drawings": list_drawings(),
        "risk": desk.risk(),
        "target": desk.target(),
    }


# ---------------------------------------------------------------------------
# THE AI REQUEST — JMAK writes the scanner script (botscript.py)
#
# This is the ONLY place where an AI is involved in the Traders Bot: JMAK is
# asked (once) to write a script that implements the user's strategy.  The
# script is validated, stored, and from then on runs offline.
# ---------------------------------------------------------------------------
_BUILD = {"running": False, "strategy_id": "", "strategy_name": "", "agent": "",
          "started": 0.0, "attempt": 0, "error": "", "message": "", "finished": 0.0,
          "kept_previous": False}


def build_state() -> dict:
    return dict(_BUILD)


def _stopped_since(t0: float) -> bool:
    return float(_HARD_STOP.get("at") or 0.0) > t0


def build_script(runner, agent: str = "", strategy_id: str = "", retries: int = 1) -> dict:
    """Ask JMAK (the AI) to write the offline scanner script for a strategy.

    ``runner(message, timeout)`` → ``(ok, reply)`` is the single AI call; all the
    rest — validating what JMAK wrote, storing it, and asking again once with
    the exact reason it was rejected — happens here, offline.

    Returns the report of :func:`botscript.save` (``ok`` is True only when
    JMAK's script was accepted and is now the scanner the bot runs).
    """
    import botscript
    st = _strategy_by_id(strategy_id)
    t0 = time.time()
    _BUILD.update({"running": True, "started": t0, "attempt": 0, "error": "",
                   "agent": agent or "", "strategy_id": (st or {}).get("id", ""),
                   "strategy_name": (st or {}).get("name", ""), "message": "",
                   "finished": 0.0, "kept_previous": False})
    if st is None:
        _BUILD.update({"running": False, "error": NO_STRATEGY})
        return {"ok": False, "error": NO_STRATEGY, "errors": [NO_STRATEGY]}

    path = botscript.script_path(st["id"])
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)   # so write_file always lands
    except Exception:
        pass
    try:
        before_m = os.path.getmtime(path) if os.path.exists(path) else 0.0
    except Exception:
        before_m = 0.0
    before_src = botscript.source_of(st["id"])
    errors, source, reply = None, "", ""
    attempts = max(1, int(retries) + 1)
    for attempt in range(1, attempts + 1):
        _BUILD["attempt"] = attempt
        msg, _st = build_request(st["id"], errors=errors)
        _BUILD["message"] = f"asking {agent or 'JMAK'} to write the scanner script (try {attempt})"
        try:
            _ok, reply = runner(msg, 900.0)
        except Exception as e:
            _ok, reply = False, f"{type(e).__name__}: {e}"
        if _stopped_since(t0):
            _BUILD.update({"running": False, "error": "stopped by the Hard Stop"})
            return {"ok": False, "error": "stopped by the Hard Stop",
                    "errors": ["stopped by the Hard Stop"]}
        # 1) did JMAK write the file?  2) did it paste the script in its reply?
        source = ""
        try:
            if os.path.exists(path):
                now_src = botscript.source_of(st["id"])
                now_m = os.path.getmtime(path)
                if now_src and (now_src != before_src or now_m > before_m):
                    source, before_src, before_m = now_src, now_src, now_m
        except Exception:
            source = ""
        if not source:
            source = botscript.extract_code(reply)
        if not source:
            errors = ["JMAK did not write the scanner script — it must call "
                      f"write_file(path=\"{path}\", content=...) or reply with the script "
                      "inside one ```python code block"]
            snippet = " ".join(str(reply or "").split())[:220]
            if snippet:
                errors.append("JMAK replied: " + snippet)
            continue
        rep = botscript.validate(source)
        if rep.get("ok"):
            report = botscript.save(st, source, agent=agent or "",
                                    reply=str(reply or "")[:2000], report=rep)
            _BUILD.update({"running": False, "finished": time.time(), "error": ""})
            return report
        errors = list(rep.get("errors") or ["the script was rejected"])
        _BUILD["error"] = "; ".join(errors)[:400]

    # every attempt failed
    if botscript.status(st).get("state") == "ready":
        # a working script is already in place — never throw it away for a failed rebuild
        _BUILD.update({"running": False, "finished": time.time(), "kept_previous": True,
                       "error": "; ".join(errors)[:400]})
        return {"ok": False, "kept_previous": True, "errors": errors,
                "error": "; ".join(errors)[:400],
                "message": "the previous working scanner script was kept"}
    report = botscript.save(st, source or "", agent=agent or "",
                            reply=str(reply or "")[:2000],
                            report={"ok": False, "errors": errors, "warnings": [],
                                    "api": 0, "steps": 0, "side": ""})
    _BUILD.update({"running": False, "finished": time.time(),
                   "error": "; ".join(errors)[:400]})
    report["errors"] = errors
    report["error"] = "; ".join(errors)[:400]
    return report


def _mt5_status() -> dict:
    try:
        import mt5auto
        return mt5auto.status_dict()
    except Exception:
        return {}


def _strategy_list() -> list:
    try:
        import strategy
        return strategy.list_strategies()
    except Exception:
        return []


def reset_all() -> None:
    """Used by the tests — wipes the traders-bot store."""
    with _LOCK:
        _atomic_json(state_path(), {})
        _atomic_json(signals_path(), [])
        _atomic_json(drawings_path(), {})
    stop_auto_scan()
