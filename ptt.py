"""
JMAK — ptt.py  ·  hold-to-talk (push-to-talk) engine  (macOS)
===========================================================

What this module adds to JMAK
-----------------------------
1. **Hold-to-talk** — press and hold the 🎙 button in the message bar (or the
   push-to-talk key), speak, and let go.  The microphone closes the moment the
   button is released and the sentence is turned into text.
2. **Auto-send on release** — when ``ptt_auto_send`` is on (the default) the
   transcribed text is sent to the agent the instant the hold button is
   released.  Switch it off and the text is simply dropped into the message box
   so it can be edited before sending.
3. **Key mapping** — the push-to-talk key is a user setting (``ptt_key``, e.g.
   ``alt+f8``, ``ctrl+shift+space``, ``f13``, ``cmd+shift+d`` …).  A system-wide
   keyboard hook (Quartz event tap through ``pynput``) watches that key even
   while **another application is focused**, so JMAK can be talked to from
   inside any other app — the JMAK window never needs to be in front.

Why speech recognition happens here and not in the web page
-----------------------------------------------------------
The JMAK UI is a web page, but a native macOS window is a ``WKWebView`` which
does **not** implement the Web Speech API (``webkitSpeechRecognition`` exists
but never starts, and ``getUserMedia`` never resolves).  So in the native
window the recording and the transcription are done natively:

* **Apple Speech framework** (``SFSpeechRecognizer`` + ``AVAudioEngine``) — the
  same on-device engine macOS dictation uses.  Streaming partial results, no
  API key, no network needed.
* **Whisper fallback** — if Apple Speech is unavailable (permission denied,
  unsupported language …) and an OpenAI/Groq key is configured, the audio is
  recorded locally and sent to ``/audio/transcriptions`` instead.

When JMAK is opened in a normal browser the web page keeps using the browser's
own SpeechRecognition, exactly as before.

Nothing in this module has import-time side effects, and every framework
(pyobjc / pynput / sounddevice) is imported lazily so the rest of JMAK keeps
working when one of them is missing.
"""
from __future__ import annotations

import io
import re
import sys
import json
import time
import wave
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# DEFAULTS
# ---------------------------------------------------------------------------
#: Default push-to-talk key.  Option + F8 is not used by macOS or by any common
#: app, and it cannot type a character into a text field.
DEFAULT_PTT_KEY = "alt+f8"
#: A single hold is force-stopped after this many seconds (safety net).
MAX_HOLD_SECONDS = 180.0
#: Minimum time between two UI pushes of the partial transcript.
_PARTIAL_PUSH_MIN_INTERVAL = 0.12

# ---------------------------------------------------------------------------
# KEY MAPPING — canonical key specs
# ---------------------------------------------------------------------------
# Canonical form:  "alt+f8" · "ctrl+shift+space" · "f13" · "cmd+d"
# (modifiers always in this order: ctrl, alt, shift, cmd — then the key).
MOD_ORDER = ("ctrl", "alt", "shift", "cmd")

MOD_ALIASES = {
    "ctrl": "ctrl", "control": "ctrl", "ctl": "ctrl", "^": "ctrl",
    "alt": "alt", "option": "alt", "opt": "alt", "optn": "alt", "⌥": "alt",
    "shift": "shift", "⇧": "shift",
    "cmd": "cmd", "command": "cmd", "meta": "cmd", "super": "cmd", "win": "cmd",
    "⌘": "cmd", "⌘cmd": "cmd",
}

# macOS ANSI virtual key codes -> canonical key name.  Matching on the virtual
# key code (not on the typed character) keeps the hotkey on the same *physical*
# key whatever keyboard layout is active.
_MAC_VK = {
    0: "a", 1: "s", 2: "d", 3: "f", 4: "h", 5: "g", 6: "z", 7: "x", 8: "c",
    9: "v", 11: "b", 12: "q", 13: "w", 14: "e", 15: "r", 16: "y", 17: "t",
    18: "1", 19: "2", 20: "3", 21: "4", 22: "6", 23: "5", 24: "=", 25: "9",
    26: "7", 27: "-", 28: "8", 29: "0", 30: "]", 31: "o", 32: "u", 33: "[",
    34: "i", 35: "p", 36: "return", 37: "l", 38: "j", 39: "'", 40: "k",
    41: ";", 42: "\\", 43: ",", 44: "/", 45: "n", 46: "m", 47: ".",
    48: "tab", 49: "space", 50: "`", 51: "delete", 53: "escape",
    96: "f5", 97: "f6", 98: "f7", 99: "f3", 100: "f8", 101: "f9",
    103: "f11", 105: "f13", 107: "f14", 109: "f10", 111: "f12",
    114: "insert", 115: "home", 116: "pageup", 117: "forwarddelete",
    118: "f4", 119: "end", 120: "f2", 121: "pagedown", 122: "f1",
    123: "left", 124: "right", 125: "down", 126: "up",
}

# modifier virtual key codes (left + right variants)
_MOD_VK = {
    55: "cmd", 54: "cmd", 56: "shift", 60: "shift",
    58: "alt", 61: "alt", 59: "ctrl", 62: "ctrl",
}

# Friendly aliases accepted in a key spec
KEY_ALIASES = {
    "space": "space", "spacebar": "space", " ": "space",
    "return": "return", "enter": "return", "↩": "return",
    "esc": "escape", "escape": "escape",
    "tab": "tab", "backspace": "delete", "delete": "delete", "del": "delete",
    "forwarddelete": "forwarddelete", "fwddelete": "forwarddelete", "forward_delete": "forwarddelete",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "arrowup": "up", "arrowdown": "down", "arrowleft": "left", "arrowright": "right",
    "home": "home", "end": "end", "insert": "insert", "help": "insert",
    "pageup": "pageup", "pgup": "pageup", "page_up": "pageup",
    "pagedown": "pagedown", "pgdn": "pagedown", "page_down": "pagedown",
    "grave": "`", "minus": "-", "equal": "=", "plus": "=",
    "comma": ",", "period": ".", "dot": ".", "slash": "/", "backslash": "\\",
    "semicolon": ";", "quote": "'", "bracketleft": "[", "bracketright": "]",
}

VALID_KEYS = set(_MAC_VK.values()) | {f"f{i}" for i in range(1, 21)} | set(KEY_ALIASES.values())

#: canonical key name -> macOS virtual key code (first match wins)
KEY_VK: Dict[str, int] = {}
for _vk, _name in sorted(_MAC_VK.items()):
    KEY_VK.setdefault(_name, _vk)

_PRETTY_MOD = {"ctrl": "Ctrl", "alt": "Option", "shift": "Shift", "cmd": "⌘ Cmd"}
_PRETTY_KEY = {
    "space": "Space", "return": "Return", "escape": "Esc", "tab": "Tab",
    "delete": "Delete", "forwarddelete": "Fn+Delete", "pageup": "Page Up",
    "pagedown": "Page Down", "up": "↑", "down": "↓", "left": "←", "right": "→",
    "insert": "Insert", "home": "Home", "end": "End",
}


def split_spec(spec: Any) -> Tuple[set, str]:
    """Split a key spec into (modifier set, key name).  ``("", set())`` if invalid."""
    if spec is None:
        return set(), ""
    if isinstance(spec, (list, tuple)):
        parts = [str(p) for p in spec]
    else:
        raw = str(spec).strip()
        if not raw:
            return set(), ""
        parts = [p for p in re.split(r"\s*\+\s*", raw) if p != ""]
    mods: set = set()
    key = ""
    for p in parts:
        low = p.strip().lower()
        if not low:
            continue
        if low in MOD_ALIASES:
            mods.add(MOD_ALIASES[low])
        elif low in KEY_ALIASES:
            key = KEY_ALIASES[low]
        elif low in VALID_KEYS:
            key = low
        else:
            return set(), ""
    return mods, key


def normalize_key_spec(spec: Any, default: str = "") -> str:
    """Return the canonical form of a key spec, or ``default`` when invalid/empty.

    ``normalize_key_spec("Alt + F8")`` -> ``"alt+f8"``
    ``normalize_key_spec("nonsense")`` -> ``""`` (or ``default``)
    """
    mods, key = split_spec(spec)
    if not key:
        return default
    parts = [m for m in MOD_ORDER if m in mods]
    parts.append(key)
    out = "+".join(parts)
    return out or default


def pretty_key_spec(spec: Any) -> str:
    """Human readable form: ``"alt+f8"`` -> ``"Option + F8"``."""
    mods, key = split_spec(spec)
    if not key:
        return "not set"
    parts = [_PRETTY_MOD[m] for m in MOD_ORDER if m in mods]
    parts.append(_PRETTY_KEY.get(key, key.upper() if len(key) == 1 else key.capitalize()))
    return " + ".join(parts)


def canon_key(k: Any) -> Optional[Tuple[str, str]]:
    """Canonicalise a pynput key event to ``("mod"|"key", name)``."""
    if k is None:
        return None
    vk = getattr(k, "vk", None)
    if vk is None:
        vk = getattr(getattr(k, "value", None), "vk", None)
    if vk is not None:
        if vk in _MOD_VK:
            return ("mod", _MOD_VK[vk])
        if vk in _MAC_VK:
            return ("key", _MAC_VK[vk])
    name = getattr(k, "name", None)
    if isinstance(name, str) and name:
        low = name.lower()
        if low in ("alt", "alt_l", "alt_r", "alt_gr"):
            return ("mod", "alt")
        if low in ("ctrl", "ctrl_l", "ctrl_r"):
            return ("mod", "ctrl")
        if low in ("shift", "shift_l", "shift_r"):
            return ("mod", "shift")
        if low in ("cmd", "cmd_l", "cmd_r"):
            return ("mod", "cmd")
        if low in KEY_ALIASES:
            return ("key", KEY_ALIASES[low])
        if low in VALID_KEYS:
            return ("key", low)
    ch = getattr(k, "char", None)
    if isinstance(ch, str) and ch:
        low = ch.lower()
        if low in KEY_ALIASES:
            return ("key", KEY_ALIASES[low])
        if low in VALID_KEYS:
            return ("key", low)
    return None


def _ax_trusted(prompt: bool = False) -> bool:
    """True when this process may install a global keyboard hook (Accessibility)."""
    if sys.platform != "darwin":
        return True
    try:
        from ApplicationServices import (AXIsProcessTrusted,
                                         AXIsProcessTrustedWithOptions,
                                         kAXTrustedCheckOptionPrompt)
    except Exception:
        return True                     # cannot tell — let pynput try
    try:
        if AXIsProcessTrusted():
            return True
        if prompt:
            try:
                AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True})
            except Exception:
                pass
        return False
    except Exception:
        return True


# ---------------------------------------------------------------------------
# GLOBAL HOTKEY  (works while another app is focused)
# ---------------------------------------------------------------------------
class GlobalHotkey:
    """A system-wide push-to-talk key: fires ``on_down`` when the key (plus its
    modifiers) goes down and ``on_up`` when it — or one of its modifiers — is
    released.  The key is *not* swallowed, so it keeps working normally in
    other apps.

    The preferred backend is a raw **Quartz event tap** (``CGEventTapCreate``):
    it hands us the exact modifier flags and virtual key code of every key
    event, so ``ctrl+shift+d`` / ``option+f8`` / ``f13`` all match reliably and
    the key can be changed in place (:meth:`set_spec`) without ever tearing the
    tap down — which on macOS would kill the process (SIGILL) while the Cocoa
    run loop is active.  ``pynput`` is used as a fallback when Quartz is not
    importable.
    """

    def __init__(self, spec: str = "", on_down: Optional[Callable[[], None]] = None,
                 on_up: Optional[Callable[[], None]] = None):
        self._spec = ""
        self._mods: set = set()
        self._key = ""
        self.on_down = on_down or (lambda: None)
        self.on_up = on_up or (lambda: None)
        self.reason = ""
        self._active = False
        self._down: set = set()            # pynput backend bookkeeping
        self._lock = threading.RLock()
        self._trusted = True
        self._created_untrusted = False     # tap made before permission existed
        self._unavailable = ""
        self._error = ""
        self._backend = ""                 # "quartz" | "pynput" | ""
        self._thread: Optional[threading.Thread] = None
        self._tap = None
        self._started = threading.Event()
        self._tap_ok = False
        self._pynput_listener = None
        self.set_spec(spec)

    # -- key spec ----------------------------------------------------------
    @property
    def spec(self) -> str:
        return self._spec

    @property
    def key(self) -> str:
        return self._key

    @property
    def mods(self) -> set:
        return self._mods

    def set_spec(self, spec: Any) -> str:
        """Change the key in place — the event tap is never re-created."""
        norm = normalize_key_spec(spec)
        mods, key = split_spec(norm)
        with self._lock:
            self._spec, self._mods, self._key = norm, mods, key
            self._active = False
            self._down.clear()
        return norm

    # -- lifecycle ---------------------------------------------------------
    def start(self, spec: Optional[Any] = None) -> bool:
        if spec is not None:
            self.set_spec(spec)
        if not self._spec:
            return False
        if self._thread is not None and self._thread.is_alive():
            return self._trusted
        if self._backend == "pynput" and self._pynput_listener is not None and self.alive():
            return self._trusted
        self._trusted = _ax_trusted(prompt=True) if sys.platform == "darwin" else True
        self._created_untrusted = not self._trusted
        if self._start_quartz():
            self._backend = "quartz"
            return self._trusted
        if self._start_pynput():
            self._backend = "pynput"
            return self._trusted
        return False

    def _start_quartz(self) -> bool:
        try:
            import Quartz  # noqa: F401
        except Exception as e:
            self._unavailable = f"Quartz is not available ({e})"
            return False
        self._started.clear()
        self._tap_ok = False
        self._thread = threading.Thread(target=self._quartz_thread, name="jmak-hotkey",
                                        daemon=True)
        self._thread.start()
        self._started.wait(3.0)
        if not self._tap_ok:
            self._thread = None
            return False
        return True

    def _quartz_thread(self) -> None:
        try:
            import Quartz
        except Exception:
            self._started.set()
            return

        def _cb(proxy, type_, event, refcon):
            try:
                self._on_quartz_event(Quartz, type_, event)
            except Exception:
                pass
            return event

        try:
            mask = (Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown)
                    | Quartz.CGEventMaskBit(Quartz.kCGEventKeyUp)
                    | Quartz.CGEventMaskBit(Quartz.kCGEventFlagsChanged))
            tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap,
                                          Quartz.kCGHeadInsertEventTap,
                                          Quartz.kCGEventTapOptionListenOnly,
                                          mask, _cb, None)
        except Exception as e:
            self._error = f"{type(e).__name__}: {e}"
            tap = None
        if tap is None:
            if not self._trusted:
                self.reason = ("Accessibility permission is required for the global key "
                               "(System Settings → Privacy & Security → Accessibility)")
            else:
                self._error = self._error or "could not create the keyboard event tap"
            self._tap_ok = False
            self._started.set()
            return
        try:
            self._tap = tap
            self._tap_ok = True
            src = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
            rl = Quartz.CFRunLoopGetCurrent()
            Quartz.CFRunLoopAddSource(rl, src, Quartz.kCFRunLoopDefaultMode)
            Quartz.CGEventTapEnable(tap, True)
            self._started.set()
            Quartz.CFRunLoopRun()
        except Exception as e:
            self._error = f"{type(e).__name__}: {e}"
            self._tap_ok = False
            self._started.set()

    def _on_quartz_event(self, Quartz, type_, event) -> None:
        # macOS disables a tap after a timeout or when "secure input" kicks in —
        # switch it straight back on so the hotkey keeps working.
        if type_ in (getattr(Quartz, "kCGEventTapDisabledByTimeout", -1),
                     getattr(Quartz, "kCGEventTapDisabledByUserInput", -2)):
            try:
                Quartz.CGEventTapEnable(self._tap, True)
            except Exception:
                pass
            return
        try:
            kc = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventKeycode)
            flags = Quartz.CGEventGetFlags(event)
        except Exception:
            return
        held = set()
        if flags & Quartz.kCGEventFlagMaskControl:
            held.add("ctrl")
        if flags & Quartz.kCGEventFlagMaskAlternate:
            held.add("alt")
        if flags & Quartz.kCGEventFlagMaskShift:
            held.add("shift")
        if flags & Quartz.kCGEventFlagMaskCommand:
            held.add("cmd")
        fire_down = fire_up = False
        with self._lock:
            if not self._key:
                return
            want_vk = KEY_VK.get(self._key)
            if type_ == Quartz.kCGEventKeyDown:
                if kc == want_vk and not self._active and self._mods <= held:
                    self._active = True
                    fire_down = True
            elif type_ == Quartz.kCGEventKeyUp:
                if kc == want_vk and self._active:
                    self._active = False
                    fire_up = True
            else:                                   # flagsChanged = a modifier moved
                if self._active and not (self._mods <= held):
                    self._active = False
                    fire_up = True
        if fire_down:
            self._fire_down()
        if fire_up:
            self._fire_up()

    def _start_pynput(self) -> bool:
        try:
            from pynput import keyboard
        except Exception as e:                                # pragma: no cover
            self._unavailable = self._unavailable or f"pynput is not installed ({e})"
            return False
        try:
            self._pynput_listener = keyboard.Listener(on_press=self._on_press,
                                                      on_release=self._on_release)
            try:
                self._pynput_listener.daemon = True
            except Exception:
                pass
            self._pynput_listener.start()
        except Exception as e:                                # pragma: no cover
            self._error = f"{type(e).__name__}: {e}"
            return False
        return True

    def stop(self) -> None:
        """Detach.  Deliberately does NOT tear the event tap down (see the
        class docstring) — the listener thread is a daemon and dies with the
        app."""
        with self._lock:
            self._active = False
            self._down.clear()
        self._pynput_listener = None

    def alive(self) -> bool:
        if self._backend == "quartz":
            return bool(self._thread is not None and self._thread.is_alive() and self._tap_ok)
        try:
            return bool(self._pynput_listener is not None
                        and self._pynput_listener.is_alive())
        except Exception:
            return False

    def needs_restart(self) -> bool:
        """True when this tap was created *before* Accessibility was granted —
        such a tap never receives events, so the engine must build a fresh one
        once the permission exists."""
        if not self._created_untrusted:
            return False
        if sys.platform != "darwin":
            return False
        return bool(_ax_trusted(prompt=False))

    def state(self) -> str:
        if self._unavailable:
            return "unavailable"
        if self._error:
            return "error"
        if not self._spec:
            return "off"
        if self._backend == "":
            return "off"
        if not self.alive():
            return "stopped"
        if not self._trusted:
            return "no-permission"     # tapped, but macOS delivers nothing yet
        return "running"

    @property
    def status(self) -> str:
        return self.state()

    def status_info(self) -> Dict[str, Any]:
        st = self.state()
        reason = self._unavailable or self._error
        if st == "no-permission":
            reason = self.reason or "Accessibility permission is required"
        return {"state": st, "reason": reason or "", "key": self._spec,
                "key_pretty": pretty_key_spec(self._spec), "alive": self.alive(),
                "backend": self._backend}

    # -- events (pynput fallback) -----------------------------------------
    def _fire_down(self) -> None:
        try:
            self.on_down()
        except Exception:
            pass

    def _fire_up(self) -> None:
        try:
            self.on_up()
        except Exception:
            pass

    def _on_press(self, key) -> None:
        c = canon_key(key)
        if not c:
            return
        kind, tok = c
        fire = False
        with self._lock:
            if not self._spec:
                return
            if kind == "mod":
                self._down.add("mod:" + tok)
                return
            self._down.add(tok)
            if tok == self._key and not self._active:
                mods_down = {t[4:] for t in self._down if t.startswith("mod:")}
                if self._mods <= mods_down:
                    self._active = True
                    fire = True
        if fire:
            self._fire_down()

    def _on_release(self, key) -> None:
        c = canon_key(key)
        if not c:
            return
        kind, tok = c
        fire = False
        with self._lock:
            if kind == "mod":
                self._down.discard("mod:" + tok)
                if tok in self._mods and self._active:
                    self._active = False
                    fire = True
            else:
                self._down.discard(tok)
                if tok == self._key and self._active:
                    self._active = False
                    fire = True
        if fire:
            self._fire_up()


# ---------------------------------------------------------------------------
# SPEECH -> TEXT ENGINES
# ---------------------------------------------------------------------------
def apple_speech_available(lang: str = "en-US", request: bool = True) -> Tuple[bool, str]:
    """Is the Apple Speech framework usable for ``lang``?  (asks for permission once)"""
    try:
        import Speech, Foundation
    except Exception as e:
        return False, f"Apple Speech framework is not available ({e})"
    try:
        status = int(Speech.SFSpeechRecognizer.authorizationStatus())
        if status in (0, 2) and request:
            status = _request_speech_auth()
        if status == 1:
            return False, ("Speech Recognition permission was denied — enable it in "
                           "System Settings → Privacy & Security → Speech Recognition")
        if status != 3:
            return False, ("Speech Recognition is not authorised — enable it in "
                           "System Settings → Privacy & Security → Speech Recognition")
        rec = Speech.SFSpeechRecognizer.alloc().initWithLocale_(
            Foundation.NSLocale.localeWithLocaleIdentifier_(lang or "en-US"))
        if rec is None or not rec.isAvailable():
            return False, f"Apple speech recognition is not available for '{lang}'"
        return True, ""
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"


def _request_speech_auth(timeout: float = 40.0) -> int:
    """Ask macOS for Speech Recognition permission and wait for the answer."""
    try:
        import Speech
    except Exception:
        return 0
    done = threading.Event()

    def _cb(_status):
        try:
            done.set()
        except Exception:
            pass
    try:
        Speech.SFSpeechRecognizer.requestAuthorization_(_cb)
    except Exception:
        return int(Speech.SFSpeechRecognizer.authorizationStatus())
    done.wait(timeout)
    try:
        return int(Speech.SFSpeechRecognizer.authorizationStatus())
    except Exception:
        return 0


class _AppleSpeechSession:
    """One hold-to-talk recording through AVAudioEngine + SFSpeechRecognizer."""

    name = "apple"

    def __init__(self, lang: str = "en-US", on_partial: Optional[Callable[[str], None]] = None,
                 on_error: Optional[Callable[[str], None]] = None):
        self.lang = lang or "en-US"
        self._on_partial = on_partial or (lambda s: None)
        self._on_error = on_error or (lambda s: None)
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._done = threading.Event()
        self._final_event = threading.Event()
        self._restart_flag = False
        self._last_partial = ""
        self._final_text = ""
        self._error_text = ""
        self._result = ""
        self._thread: Optional[threading.Thread] = None
        self._req = None
        self._task = None
        self._engine = None
        self._start_error = ""

    # -- public ------------------------------------------------------------
    def start(self, timeout: float = 6.0) -> Tuple[bool, str]:
        self._thread = threading.Thread(target=self._run, name="ptt-apple", daemon=True)
        self._thread.start()
        self._ready.wait(timeout)
        if self._start_error:
            return False, self._start_error
        if not self._ready.is_set():
            return False, "the microphone did not start in time"
        return True, ""

    def stop(self, timeout: float = 5.0) -> str:
        self._stop.set()
        if self._thread is not None:
            self._done.wait(timeout)
        return (self._result or self._last_partial or "").strip()

    # -- internals ---------------------------------------------------------
    def _fail(self, why: str) -> None:
        self._start_error = why
        self._error_text = why
        self._ready.set()
        self._done.set()

    def _build_request(self, Speech):
        req = Speech.SFSpeechAudioBufferRecognitionRequest.alloc().init()
        try:
            req.setShouldReportPartialResults_(True)
        except Exception:
            pass
        try:
            if bool(self._recognizer.supportsOnDeviceRecognition()):
                req.setRequiresOnDeviceRecognition_(True)
        except Exception:
            pass
        return req

    def _handler(self, result, error):
        try:
            if error is not None:
                code = 0
                try:
                    code = int(error.code())
                except Exception:
                    pass
                desc = ""
                try:
                    desc = str(error.localizedDescription())
                except Exception:
                    desc = str(error)
                # 1110 = "No speech detected", 203/216/1101 = transient/retry:
                # restart the recognition task quietly — the microphone stays
                # open, so the user can still start speaking.
                if not self._stop.is_set() and not self._last_partial:
                    self._restart_flag = True
                    return
                self._error_text = desc or f"speech error {code}"
                return
            if result is None:
                return
            text = ""
            try:
                text = str(result.bestTranscription().formattedString() or "")
            except Exception:
                text = ""
            if text:
                self._last_partial = text
                try:
                    self._on_partial(text)
                except Exception:
                    pass
            try:
                if bool(result.isFinal()):
                    self._final_text = text
                    self._final_event.set()
            except Exception:
                pass
        except Exception:
            pass

    def _install_task(self, Speech):
        self._req = self._build_request(Speech)
        self._task = self._recognizer.recognitionTaskWithRequest_resultHandler_(
            self._req, self._handler)

    def _run(self):
        try:
            import Speech
            import Foundation
            import AVFoundation
        except Exception as e:
            self._fail(f"Apple Speech framework is not available ({e})")
            return
        try:
            self._recognizer = Speech.SFSpeechRecognizer.alloc().initWithLocale_(
                Foundation.NSLocale.localeWithLocaleIdentifier_(self.lang))
            if self._recognizer is None or not self._recognizer.isAvailable():
                self._fail(f"Apple speech recognition is not available for '{self.lang}'")
                return
            self._install_task(Speech)
            engine = AVFoundation.AVAudioEngine.alloc().init()
            self._engine = engine
            inp = engine.inputNode()
            fmt = inp.outputFormatForBus_(0)

            def _tap(buffer, _when):
                r = self._req
                if r is not None:
                    try:
                        r.appendAudioPCMBuffer_(buffer)
                    except Exception:
                        pass
            self._tap = _tap
            inp.installTapOnBus_bufferSize_format_block_(0, 1024, fmt, _tap)
            engine.prepare()
            ok, err = engine.startAndReturnError_(None)
            if not ok:
                self._fail(f"could not start the microphone ({err})")
                return
            self._ready.set()

            rl = Foundation.NSRunLoop.currentRunLoop()
            deadline = time.time() + MAX_HOLD_SECONDS
            while not self._stop.is_set() and time.time() < deadline:
                if self._restart_flag:
                    self._restart_flag = False
                    try:
                        self._install_task(Speech)
                    except Exception:
                        pass
                rl.runMode_beforeDate_(Foundation.NSDefaultRunLoopMode,
                                       Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.04))

            # ---- release: close the request first so the last words are flushed
            try:
                self._req.endAudio()
            except Exception:
                pass
            time.sleep(0.15)
            try:
                engine.stop()
            except Exception:
                pass
            try:
                inp.removeTapOnBus_(0)
            except Exception:
                pass
            # give the recogniser a moment to settle, then prefer whatever text
            # we have (the on-device final callback is sometimes empty)
            grace = time.time() + 1.6
            while time.time() < grace:
                if self._final_event.is_set() and self._final_text:
                    break
                rl.runMode_beforeDate_(Foundation.NSDefaultRunLoopMode,
                                       Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.04))
            # a short tail so trailing partials are not lost
            tail = time.time() + 0.35
            while time.time() < tail:
                rl.runMode_beforeDate_(Foundation.NSDefaultRunLoopMode,
                                       Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.04))
            text = (self._final_text or "").strip()
            if not text or len(self._last_partial) > len(text):
                text = (self._last_partial or "").strip()
            self._result = text
            if not text and self._error_text:
                try:
                    self._on_error(self._error_text)
                except Exception:
                    pass
        except Exception as e:                                   # pragma: no cover
            if not self._ready.is_set():
                self._fail(f"{type(e).__name__}: {e}")
            else:
                self._error_text = f"{type(e).__name__}: {e}"
        finally:
            self._ready.set()
            self._done.set()


def whisper_transcribe(wav_bytes: bytes, cfg: Dict[str, Any], lang: str = "") -> str:
    """Send a WAV to an OpenAI-compatible /audio/transcriptions endpoint."""
    import requests
    base = str(cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
    url = base + "/audio/transcriptions"
    model = str(cfg.get("model") or "whisper-1")
    data: Dict[str, Any] = {"model": model, "response_format": "json"}
    if lang:
        data["language"] = str(lang).split("-")[0].lower()
    r = requests.post(url, headers={"Authorization": f"Bearer {cfg.get('api_key', '')}"},
                      files={"file": ("speech.wav", wav_bytes, "audio/wav")},
                      data=data, timeout=90)
    if r.status_code >= 400:
        raise RuntimeError(f"transcription failed ({r.status_code}): {r.text[:180]}")
    try:
        return str((r.json() or {}).get("text") or "").strip()
    except Exception:
        return ""


class _WhisperSession:
    """Record with sounddevice, transcribe on release through Whisper."""

    name = "whisper"

    def __init__(self, lang: str, cfg: Dict[str, Any],
                 on_partial: Optional[Callable[[str], None]] = None,
                 on_error: Optional[Callable[[str], None]] = None):
        self.lang = lang or "en-US"
        self.cfg = cfg or {}
        self._on_partial = on_partial or (lambda s: None)
        self._on_error = on_error or (lambda s: None)
        self._chunks: List[Any] = []
        self._stream = None
        self._sr = 16000
        self._lock = threading.Lock()

    def start(self, timeout: float = 5.0) -> Tuple[bool, str]:
        try:
            import sounddevice as sd
        except Exception as e:
            return False, f"sounddevice is not installed ({e})"
        try:
            self._stream = sd.InputStream(samplerate=self._sr, channels=1,
                                          dtype="int16", callback=self._cb)
            self._stream.start()
        except Exception as e:
            return False, f"could not start the microphone ({e})"
        return True, ""

    def _cb(self, indata, frames, time_info, status):          # audio thread
        try:
            with self._lock:
                self._chunks.append(indata.copy())
        except Exception:
            pass

    def stop(self, timeout: float = 6.0) -> str:
        try:
            if self._stream is not None:
                self._stream.stop()
                self._stream.close()
        except Exception:
            pass
        try:
            import numpy as np
        except Exception:
            return ""
        with self._lock:
            chunks, self._chunks = self._chunks, []
        if not chunks:
            return ""
        pcm = np.concatenate(chunks, axis=0)
        if pcm.size == 0:
            return ""
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self._sr)
            w.writeframes(pcm.tobytes())
        try:
            return whisper_transcribe(buf.getvalue(), self.cfg, self.lang).strip()
        except Exception as e:
            try:
                self._on_error(str(e))
            except Exception:
                pass
            return ""


# ---------------------------------------------------------------------------
# THE ENGINE — shared state for the UI (poll + push), the hotkey and the mic
# ---------------------------------------------------------------------------
class PttEngine:
    """Hold-to-talk state machine.

    ``settings_getter``  -> the voice-settings dict (``agent.settings["voice"]``)
    ``notify``           -> called with a state dict on every change (UI push)
    ``whisper_getter``   -> returns ``{"api_key", "base_url", "model"}`` or None
    """

    def __init__(self, settings_getter: Optional[Callable[[], dict]] = None,
                 notify: Optional[Callable[[dict], None]] = None,
                 whisper_getter: Optional[Callable[[], Optional[dict]]] = None):
        self._get_settings = settings_getter or (lambda: {})
        self._notify = notify
        self._whisper_getter = whisper_getter
        self._lock = threading.RLock()
        self._session = None
        self._session_stop_lock = threading.Lock()
        self._hotkey: Optional[GlobalHotkey] = None
        self._hotkey_spec: str = ""
        self._last_perm_check = 0.0
        self.recording = False
        self.state_name = "idle"
        self.partial = ""
        self.last_text = ""
        self.error = ""
        self.seq = 0
        self.final_seq = 0
        self.started_at = 0.0
        self.engine = ""
        self.source = ""
        self._last_partial_push = 0.0
        self._start_gen = 0      # bumps on stop → cancels a start still in flight

    # ---------------- settings ----------------
    def settings(self) -> Dict[str, Any]:
        try:
            s = self._get_settings() or {}
        except Exception:
            s = {}
        return {
            "ptt_enabled": bool(s.get("ptt_enabled", True)),
            "ptt_auto_send": bool(s.get("ptt_auto_send", True)),
            "ptt_key": normalize_key_spec(s.get("ptt_key", DEFAULT_PTT_KEY)),
            "stt_lang": str(s.get("stt_lang") or "en-US"),
        }

    def start_services(self) -> None:
        """Install the global key hook and ask macOS for the voice permissions
        (both once, when the app is ready)."""
        self.reload_settings()
        try:
            threading.Thread(target=self._warm_permissions, name="ptt-perm",
                             daemon=True).start()
        except Exception:
            pass

    def _warm_permissions(self) -> None:
        """Ask for Microphone + Speech Recognition permission at start-up.

        macOS only shows those dialogs once the app actually needs them, and
        while a dialog is up it takes the focus away — which would cut short
        the very first hold-to-talk.  Asking up-front (only when the permission
        is still *undetermined*) keeps the first hold clean.  Nothing is
        recorded here: this is just the TCC prompt, no audio is captured.
        """
        try:
            if not self.settings()["ptt_enabled"]:
                return
        except Exception:
            return
        # 1) microphone
        try:
            import AVFoundation
            media = AVFoundation.AVMediaTypeAudio
            st = int(AVFoundation.AVCaptureDevice
                     .authorizationStatusForMediaType_(media))
            if st == 0:                                  # not determined yet
                done = threading.Event()
                AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
                    media, lambda _granted: done.set())
                done.wait(120.0)
        except Exception:
            pass
        # 2) speech recognition
        try:
            import Speech
            if int(Speech.SFSpeechRecognizer.authorizationStatus()) in (0, 2):
                _request_speech_auth(timeout=120.0)
        except Exception:
            pass

    def reload_settings(self) -> None:
        """Apply the current hold-to-talk settings — *in place* for the key."""
        s = self.settings()
        want = s["ptt_key"] if s["ptt_enabled"] else ""
        with self._lock:
            hk = self._hotkey
            if hk is None:
                if not want:
                    return
                hk = GlobalHotkey(want, on_down=self._hotkey_down, on_up=self._hotkey_up)
                hk.start()
                self._hotkey = hk
                return
            hk.set_spec(want)
            if want and not hk.alive():
                # the listener thread died — abandon it and start a fresh one
                hk2 = GlobalHotkey(want, on_down=self._hotkey_down, on_up=self._hotkey_up)
                hk2.start()
                self._hotkey = hk2

    def shutdown(self) -> None:
        try:
            if self._session is not None:
                self._session.stop(timeout=1.0)
        except Exception:
            pass
        with self._lock:
            self._session = None
            self.recording = False
            # never tear the Quartz tap down while Cocoa is running (SIGILL)
            if self._hotkey is not None:
                self._hotkey.stop()
                self._hotkey = None

    # ---------------- hotkey ----------------
    def _hotkey_down(self) -> None:
        self.start_recording(source="hotkey")

    def _hotkey_up(self) -> None:
        self.stop_recording()

    def _maybe_recover_hotkey(self) -> None:
        """When the global key was armed before macOS granted Accessibility,
        swap in a fresh listener as soon as the permission appears — no restart
        needed.  The old (dead) tap is abandoned, never torn down: stopping a
        listener while Cocoa runs kills the process."""
        hk = self._hotkey
        if hk is None or not hk.needs_restart():
            return
        now = time.time()
        if now - self._last_perm_check < 1.2:
            return
        self._last_perm_check = now
        with self._lock:
            cur = self._hotkey
            if cur is None or not cur.needs_restart():
                return
            fresh = GlobalHotkey(cur.spec, on_down=self._hotkey_down,
                                 on_up=self._hotkey_up)
            fresh.start()
            self._hotkey = fresh

    # ---------------- recording ----------------
    def start_recording(self, source: str = "ui") -> Dict[str, Any]:
        s = self.settings()
        if not s["ptt_enabled"]:
            return {"ok": False, "error": "Hold-to-talk is turned off in Settings"}
        with self._lock:
            if self.recording or self._session is not None:
                return {"ok": True, "already": True, "seq": self.seq}
            gen = self._start_gen
        lang = s["stt_lang"]
        # NOTE: this can block for a while — the first time it runs, macOS shows
        # the Speech Recognition permission dialog.  It happens *outside* the
        # lock so /api/ptt/state keeps answering while the user decides.
        ok, why = apple_speech_available(lang)
        cfg = None
        if not ok:
            try:
                cfg = self._whisper_getter() if self._whisper_getter else None
            except Exception:
                cfg = None
        with self._lock:
            if self.recording or self._session is not None:
                return {"ok": True, "already": True, "seq": self.seq}
            if gen != self._start_gen:
                # the button/key was released while we were waiting for the
                # permission dialog — nothing to record any more
                return {"ok": False, "cancelled": True}
            self.error = ""
            self.partial = ""
            self.source = source
            self.started_at = time.time()
            self.seq += 1
            self.state_name = "starting"
            if ok:
                sess = _AppleSpeechSession(lang, on_partial=self._on_partial,
                                           on_error=self._on_error)
                self.engine = "apple"
            elif cfg and cfg.get("api_key"):
                sess = _WhisperSession(lang, cfg, on_partial=self._on_partial,
                                       on_error=self._on_error)
                self.engine = "whisper"
            else:
                self.error = why or "no speech recognition engine is available"
                self.state_name = "idle"
                self.recording = False
                self.seq += 1
                self._emit()
                return {"ok": False, "error": self.error}

        # a long timeout: the first time, macOS shows the microphone / speech
        # permission dialog and the audio engine only starts once it is answered
        started, err = sess.start(timeout=20.0)
        if not started:
            # never leave a half-started session behind — it would hold the
            # microphone open and block the next hold
            try:
                sess.stop(timeout=1.5)
            except Exception:
                pass
        if started and gen != self._start_gen:
            # released while the microphone was opening — close it again
            try:
                sess.stop(timeout=2.0)
            except Exception:
                pass
            with self._lock:
                self.state_name = "idle"
                self.recording = False
                self.seq += 1
                self._emit()
            return {"ok": False, "cancelled": True}
        with self._lock:
            if not started:
                self.error = err or "could not start the microphone"
                self.state_name = "idle"
                self.recording = False
                self.seq += 1
                self._emit()
                return {"ok": False, "error": self.error}
            self._session = sess
            self.recording = True
            self.state_name = "recording"
            self.seq += 1
            self._emit()
            return {"ok": True, "engine": self.engine, "seq": self.seq,
                    "auto_send": s["ptt_auto_send"]}

    def stop_recording(self, cancel: bool = False) -> Dict[str, Any]:
        with self._lock:
            self._start_gen += 1          # cancels a start that is still in flight
            sess = self._session
            if sess is None:
                return {"ok": True, "text": "", "final_seq": self.final_seq,
                        "idle": True}
            self._session = None
            self.recording = False
            self.state_name = "finishing"
            self.seq += 1
            self._emit()
        text = ""
        try:
            text = (sess.stop(timeout=6.0) or "").strip()
        except Exception as e:
            text = ""
            self.error = f"{type(e).__name__}: {e}"
        with self._lock:
            self.partial = ""
            self.state_name = "idle"
            if not cancel:
                self.last_text = text
                self.final_seq += 1
            self.seq += 1
            self._emit(final=not cancel)
            out = {"ok": True, "text": text, "final_seq": self.final_seq,
                   "error": self.error, "auto_send": self.settings()["ptt_auto_send"]}
        return out

    # ---------------- callbacks from the speech engines ----------------
    def _on_partial(self, text: str) -> None:
        now = time.time()
        with self._lock:
            if not self.recording:
                return
            if text == self.partial:
                return
            self.partial = text
            self.seq += 1
            if now - self._last_partial_push < _PARTIAL_PUSH_MIN_INTERVAL:
                return
            self._last_partial_push = now
            self._emit()

    def _on_error(self, msg: str) -> None:
        with self._lock:
            self.error = str(msg)

    # ---------------- state for the UI ----------------
    def state(self) -> Dict[str, Any]:
        self._maybe_recover_hotkey()
        s = self.settings()
        with self._lock:
            hk = self._hotkey.status_info() if self._hotkey is not None else {
                "state": "off", "reason": "", "key": "", "key_pretty": "not set",
                "alive": False}
            return {
                "ok": True,
                "seq": self.seq,
                "recording": self.recording,
                "state": self.state_name,
                "partial": self.partial,
                "last_text": self.last_text,
                "final_seq": self.final_seq,
                "error": self.error,
                "engine": self.engine,
                "source": self.source,
                "elapsed": round(time.time() - self.started_at, 2) if self.recording else 0,
                "ptt_enabled": s["ptt_enabled"],
                "auto_send": s["ptt_auto_send"],
                "key": s["ptt_key"],
                "key_pretty": pretty_key_spec(s["ptt_key"]),
                "hotkey": hk,
                "lang": s["stt_lang"],
                "max_hold": MAX_HOLD_SECONDS,
            }

    def _emit(self, final: bool = False) -> None:
        cb = self._notify
        if cb is None:
            return
        try:
            d = self.state()
            d["push_final"] = bool(final)
            cb(d)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# tiny self-test:  python3 ptt.py
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("key specs:")
    for spec in ("Alt + F8", "ctrl+shift+space", "f13", "cmd+d", "F5", "bogus+key", ""):
        print(f"  {spec!r:22} -> {normalize_key_spec(spec)!r:22} pretty={pretty_key_spec(spec)!r}")
    print("apple speech:", apple_speech_available("en-US", request=False))
    print("accessibility trusted:", _ax_trusted(False))
    eng = PttEngine(settings_getter=lambda: {"ptt_key": DEFAULT_PTT_KEY})
    print("state:", json.dumps(eng.state(), indent=1)[:400])
