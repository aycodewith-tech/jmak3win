"""
profiles.py — JMAK user profiles, backup and restore
====================================================

A *profile* is one complete JMAK user: settings, API keys, chats, strategies,
the Trading section, the Traders Bot dashboard, plugins and attachments.

Layout (all inside ``$JMAK_HOME``, ``~/.jmak`` by default)::

    profiles.json              the profile registry + who is active
    profiles/<id>/…            one folder per profile (its saved data)
    backups/jmak-<name>-<ts>.zip   full backup archives you can move to
                                   another Mac / another JMAK install

The **active** profile's data is the live data in ``$JMAK_HOME`` itself — that
is exactly what JMAK already reads.  Switching to another profile first takes a
snapshot of the live data into the folder of the profile you are leaving, then
copies the new profile's folder back over the live data.

Nothing in here changes how JMAK computes anything: it only copies files.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
import zipfile

# ---------------------------------------------------------------------------
# what belongs to a user
# ---------------------------------------------------------------------------
LIVE_FILES = (
    "settings.json", "sessions.json", "history.json", "schedules.json",
    "learnings.json", "mcp_servers.json", "desk.json", "signals.jsonl",
    "strategies.json", "journal.jsonl", "mt5.json", "tradersbot.json",
    "tradersbot_signals.json", "tradersbot_drawings.json",
    "voice.json", "plugins.json",
)
LIVE_DIRS = ("plugins", "attachments", "shortcuts", "bot_scanners")

MAX_BACKUPS = 40

_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# paths
# ---------------------------------------------------------------------------
def home() -> str:
    return os.environ.get("JMAK_HOME") or os.path.expanduser("~/.jmak")


def registry_path() -> str:
    return os.path.join(home(), "profiles.json")


def profiles_dir() -> str:
    return os.path.join(home(), "profiles")


def backups_dir() -> str:
    return os.path.join(home(), "backups")


def profile_dir(pid: str) -> str:
    safe = "".join(c for c in str(pid or "") if c.isalnum() or c in "-_")[:40]
    return os.path.join(profiles_dir(), safe or "default")


# ---------------------------------------------------------------------------
# tiny helpers
# ---------------------------------------------------------------------------
def _iso(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts or time.time()))


def _slug(name: str) -> str:
    s = "".join(c.lower() if (c.isalnum() or c in " -_") else "" for c in str(name or ""))
    s = "-".join(s.split())[:28].strip("-")
    return s or "profile"


def _atomic_json(path: str, data) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    os.replace(tmp, path)


def _dir_size(path: str) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except Exception:
                    pass
    except Exception:
        pass
    return total


def _human(n: int) -> str:
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


# ---------------------------------------------------------------------------
# registry
# ---------------------------------------------------------------------------
def _read() -> dict:
    try:
        with open(registry_path(), "r", encoding="utf-8") as fh:
            d = json.load(fh)
        if isinstance(d, dict) and isinstance(d.get("profiles"), list):
            return d
    except Exception:
        pass
    return {"active": "", "profiles": []}


def _write(d: dict) -> None:
    os.makedirs(home(), exist_ok=True)
    _atomic_json(registry_path(), d)


def ensure_default() -> dict:
    """Make sure there is always at least one profile, and it is active."""
    with _LOCK:
        d = _read()
        if not d["profiles"]:
            pid = "default"
            d["profiles"] = [{"id": pid, "name": "Default", "note": "Main profile",
                              "color": "#4d6bfe", "created": _iso(), "updated": _iso()}]
            d["active"] = pid
            _write(d)
            os.makedirs(profile_dir(pid), exist_ok=True)
        if not d.get("active") or not any(p["id"] == d["active"] for p in d["profiles"]):
            d["active"] = d["profiles"][0]["id"]
            _write(d)
        return d


# ---------------------------------------------------------------------------
# snapshot / restore of the live data
# ---------------------------------------------------------------------------
def snapshot_live(pid: str) -> dict:
    """Copy the live JMAK data into the folder of profile ``pid``."""
    dest = profile_dir(pid)
    os.makedirs(dest, exist_ok=True)
    copied = []
    for fn in LIVE_FILES:
        src = os.path.join(home(), fn)
        if os.path.isfile(src):
            try:
                shutil.copy2(src, os.path.join(dest, fn))
                copied.append(fn)
            except Exception:
                pass
    for dn in LIVE_DIRS:
        src = os.path.join(home(), dn)
        if os.path.isdir(src):
            try:
                shutil.copytree(src, os.path.join(dest, dn), dirs_exist_ok=True)
                copied.append(dn + "/")
            except Exception:
                pass
    return {"ok": True, "copied": copied, "files": len(copied)}


def restore_profile(pid: str) -> dict:
    """Copy a profile folder back over the live JMAK data."""
    src = profile_dir(pid)
    if not os.path.isdir(src):
        # a brand-new profile: nothing to load — the user simply starts clean
        return {"ok": True, "restored": [], "files": 0, "fresh": True}
    restored = []
    for fn in LIVE_FILES:
        s = os.path.join(src, fn)
        if os.path.isfile(s):
            try:
                shutil.copy2(s, os.path.join(home(), fn))
                restored.append(fn)
            except Exception:
                pass
    for dn in LIVE_DIRS:
        s = os.path.join(src, dn)
        if os.path.isdir(s):
            try:
                shutil.copytree(s, os.path.join(home(), dn), dirs_exist_ok=True)
                restored.append(dn + "/")
            except Exception:
                pass
    return {"ok": True, "restored": restored, "files": len(restored)}


def _clear_live() -> int:
    """Remove the live JMAK data — used when a different profile is loaded.

    ONLY the live data files are touched: ``profiles/``, ``backups/`` and
    ``profiles.json`` stay exactly where they are, so nothing that belongs to
    another profile can ever be lost here.
    """
    n = 0
    for fn in LIVE_FILES:
        p = os.path.join(home(), fn)
        if os.path.isfile(p):
            try:
                os.remove(p)
                n += 1
            except Exception:
                pass
    for dn in LIVE_DIRS:
        p = os.path.join(home(), dn)
        if os.path.isdir(p):
            try:
                shutil.rmtree(p, ignore_errors=True)
                n += 1
            except Exception:
                pass
    return n


# ---------------------------------------------------------------------------
# profile management
# ---------------------------------------------------------------------------
def list_profiles() -> list:
    d = ensure_default()
    out = []
    for p in d["profiles"]:
        folder = profile_dir(p["id"])
        size = _dir_size(folder)
        out.append({**p, "active": p["id"] == d.get("active"),
                    "folder": folder, "size": size, "size_human": _human(size),
                    "saved": os.path.isdir(folder) and bool(os.listdir(folder))})
    return out


def active_id() -> str:
    return ensure_default().get("active", "default")


def create(name: str, clone_current: bool = False, note: str = "") -> dict:
    name = str(name or "").strip()[:40]
    if not name:
        return {"ok": False, "error": "a name is required"}
    with _LOCK:
        d = ensure_default()
        if any(p["name"].strip().lower() == name.lower() for p in d["profiles"]):
            return {"ok": False, "error": "a profile with that name already exists"}
        pid = f"{_slug(name)}-{uuid.uuid4().hex[:5]}"
        rec = {"id": pid, "name": name, "note": str(note or "")[:120],
               "color": "#4d6bfe", "created": _iso(), "updated": _iso()}
        d["profiles"].append(rec)
        _write(d)
        os.makedirs(profile_dir(pid), exist_ok=True)
        if clone_current:
            snapshot_live(d.get("active") or "default")
            src = profile_dir(d.get("active") or "default")
            try:
                shutil.copytree(src, profile_dir(pid), dirs_exist_ok=True)
            except Exception:
                pass
    return {"ok": True, "profile": rec}


def rename(pid: str, name: str) -> dict:
    name = str(name or "").strip()[:40]
    if not name:
        return {"ok": False, "error": "a name is required"}
    with _LOCK:
        d = ensure_default()
        for p in d["profiles"]:
            if p["id"] == pid:
                p["name"] = name
                p["updated"] = _iso()
                _write(d)
                return {"ok": True, "profile": p}
    return {"ok": False, "error": "profile not found"}


def delete(pid: str) -> dict:
    with _LOCK:
        d = ensure_default()
        if pid == d.get("active"):
            return {"ok": False, "error": "you cannot delete the profile you are using"}
        if len(d["profiles"]) <= 1:
            return {"ok": False, "error": "the last profile cannot be deleted"}
        keep = [p for p in d["profiles"] if p["id"] != pid]
        if len(keep) == len(d["profiles"]):
            return {"ok": False, "error": "profile not found"}
        d["profiles"] = keep
        _write(d)
        shutil.rmtree(profile_dir(pid), ignore_errors=True)
    return {"ok": True}


def activate(pid: str) -> dict:
    """Switch the active profile: save the current one, load the new one."""
    with _LOCK:
        d = ensure_default()
        cur = d.get("active") or ""
        if pid == cur:
            return {"ok": True, "active": cur, "note": "already active"}
        if not any(p["id"] == pid for p in d["profiles"]):
            return {"ok": False, "error": "profile not found"}
        # 1) save what the profile we are leaving has on disk right now
        saved = snapshot_live(cur) if cur else {"ok": True}
        # 2) wipe the live data so the new profile cannot inherit anything
        _clear_live()
        # 3) load the profile we are switching to (an empty folder = fresh user)
        loaded = restore_profile(pid)
        if not loaded.get("ok"):
            # put the old profile back — a failed switch must never lose data
            if cur:
                restore_profile(cur)
            return {"ok": False, "error": loaded.get("error", "could not load the profile")}
        d["active"] = pid
        for p in d["profiles"]:
            if p["id"] == pid:
                p["updated"] = _iso()
        _write(d)
    return {"ok": True, "active": pid, "saved": saved.get("files", 0),
            "loaded": loaded.get("files", 0)}


def current() -> dict:
    d = ensure_default()
    for p in d["profiles"]:
        if p["id"] == d.get("active"):
            return p
    return {"id": "default", "name": "Default"}


# ---------------------------------------------------------------------------
# backup / restore  (zip archives)
# ---------------------------------------------------------------------------
def backup(pid: str = "", label: str = "") -> dict:
    """Zip one profile's data into ``backups/``.  Returns the archive path."""
    with _LOCK:
        d = ensure_default()
        pid = pid or d.get("active") or "default"
        prof = next((p for p in d["profiles"] if p["id"] == pid), None)
        if prof is None:
            return {"ok": False, "error": "profile not found"}
        if pid == d.get("active"):
            snapshot_live(pid)                      # make the folder current first
        src = profile_dir(pid)
        os.makedirs(backups_dir(), exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        safe = _slug(prof["name"])
        extra = ("-" + _slug(label)) if label else ""
        name = f"jmak-{safe}{extra}-{stamp}.zip"
        path = os.path.join(backups_dir(), name)
        n = 0
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("jmak-backup.json", json.dumps({
                "app": "JMAK", "kind": "profile-backup", "profile": prof["name"],
                "profile_id": pid, "created": _iso(), "format": 1,
            }, indent=2))
            if os.path.isdir(src):
                for root, _dirs, files in os.walk(src):
                    for f in files:
                        full = os.path.join(root, f)
                        rel = os.path.relpath(full, src)
                        try:
                            z.write(full, os.path.join("data", rel))
                            n += 1
                        except Exception:
                            pass
        _prune_backups()
    return {"ok": True, "name": name, "path": path, "files": n,
            "size": os.path.getsize(path) if os.path.exists(path) else 0,
            "size_human": _human(os.path.getsize(path) if os.path.exists(path) else 0),
            "profile": prof["name"]}


def _prune_backups() -> None:
    try:
        items = sorted((os.path.join(backups_dir(), f) for f in os.listdir(backups_dir())
                        if f.endswith(".zip")), key=os.path.getmtime)
        while len(items) > MAX_BACKUPS:
            old = items.pop(0)
            try:
                os.remove(old)
            except Exception:
                pass
    except Exception:
        pass


def list_backups() -> list:
    out = []
    folder = backups_dir()
    if not os.path.isdir(folder):
        return out
    for f in sorted(os.listdir(folder), reverse=True):
        if not f.endswith(".zip"):
            continue
        full = os.path.join(folder, f)
        meta = {}
        try:
            with zipfile.ZipFile(full) as z:
                if "jmak-backup.json" in z.namelist():
                    meta = json.loads(z.read("jmak-backup.json").decode("utf-8"))
                files = len([n for n in z.namelist() if n.startswith("data/")])
        except Exception:
            files = 0
        out.append({"name": f, "path": full, "size": os.path.getsize(full),
                    "size_human": _human(os.path.getsize(full)),
                    "modified": _iso(os.path.getmtime(full)), "files": files,
                    "profile": meta.get("profile", ""), "created": meta.get("created", "")})
    return out


def restore_backup(name: str, pid: str = "", as_new: bool = False) -> dict:
    """Unzip a backup into a profile (the active one by default)."""
    name = os.path.basename(str(name or ""))
    path = os.path.join(backups_dir(), name)
    if not os.path.isfile(path):
        return {"ok": False, "error": "backup not found"}
    with _LOCK:
        d = ensure_default()
        target = pid or d.get("active") or "default"
        prof = next((p for p in d["profiles"] if p["id"] == target), None)
        if prof is None:
            return {"ok": False, "error": "profile not found"}
        if as_new:
            r = create(f"{prof['name']} (restored {time.strftime('%H:%M')})")
            if not r.get("ok"):
                return r
            target = r["profile"]["id"]
            d = ensure_default()
        # 1) unpack the archive into a staging folder FIRST — a damaged zip must
        #    never be able to wipe what is on disk right now
        staging = os.path.join(profile_dir(target), "__restoring__")
        shutil.rmtree(staging, ignore_errors=True)
        os.makedirs(staging, exist_ok=True)
        n = 0
        try:
            with zipfile.ZipFile(path) as z:
                for member in z.namelist():
                    if not member.startswith("data/") or member.endswith("/"):
                        continue
                    rel = member[len("data/"):]
                    if not rel or ".." in rel.split(os.sep):
                        continue
                    out_path = os.path.join(staging, rel)
                    if not os.path.abspath(out_path).startswith(os.path.abspath(staging)):
                        continue
                    os.makedirs(os.path.dirname(out_path), exist_ok=True)
                    with z.open(member) as src, open(out_path, "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    n += 1
        except Exception as e:
            shutil.rmtree(staging, ignore_errors=True)
            return {"ok": False, "error": f"could not read the backup: {e}"}
        if not n:
            shutil.rmtree(staging, ignore_errors=True)
            return {"ok": False, "error": "the backup is empty — nothing was changed"}

        is_active = (target == d.get("active"))
        if is_active:
            snapshot_live(target)                  # keep what is there right now
        dest = profile_dir(target)
        os.makedirs(dest, exist_ok=True)
        for fn in LIVE_FILES:
            s_ = os.path.join(staging, fn)
            if os.path.isfile(s_):
                shutil.copy2(s_, os.path.join(dest, fn))
        for dn in LIVE_DIRS:
            s_ = os.path.join(staging, dn)
            if os.path.isdir(s_):
                shutil.copytree(s_, os.path.join(dest, dn), dirs_exist_ok=True)
        shutil.rmtree(staging, ignore_errors=True)

        if is_active:
            # the live data must mirror the backup exactly
            _clear_live()
            restore_profile(target)
    return {"ok": True, "profile": target, "files": n}


def delete_backup(name: str) -> dict:
    name = os.path.basename(str(name or ""))
    path = os.path.join(backups_dir(), name)
    if not os.path.isfile(path):
        return {"ok": False, "error": "backup not found"}
    try:
        os.remove(path)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def status_dict() -> dict:
    d = ensure_default()
    return {"ok": True, "active": d.get("active", ""), "current": current(),
            "profiles": list_profiles(), "backups": list_backups(),
            "home": home(), "backups_dir": backups_dir()}


def reset_all() -> None:
    """Test helper — forget every profile and backup (never used by the UI)."""
    with _LOCK:
        shutil.rmtree(profiles_dir(), ignore_errors=True)
        shutil.rmtree(backups_dir(), ignore_errors=True)
        try:
            os.remove(registry_path())
        except Exception:
            pass
