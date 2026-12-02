#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 MobaiLC
# SPDX-License-Identifier: GPL-3.0-or-later
"""Now Playing Visualizer helper.

Runs a small WebSocket server on localhost that the plasmoid connects to. It:
  * reads ~/.config/nowplaying-viz/config.json, merges it with the built-in
    presets and pushes the result to the widget whenever the file changes;
  * links the audio of the selected applications, or of the active player,
    straight into CAVA's capture stream (they still play through your
    speakers);
  * runs CAVA on those streams (or on the whole system) and streams the bars.

Only one instance runs at a time (the port is the lock). It exits by itself
when no widget has been connected for a while.
"""

import asyncio
import base64
import copy
import hashlib
import json
import os
import re
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HOST = "127.0.0.1"
DEFAULT_PORT = 47811
# below 1024 needs root; the widget (ui/net.js) applies the same rule, so
# both sides always agree on the port
MIN_PORT, MAX_PORT = 1024, 65535
PORT_RE = re.compile(r"[0-9]{1,5}", re.ASCII)


def parse_port(text):
    """NPV_PORT as a port number, or None when it isn't a plain number in
    MIN_PORT..MAX_PORT. int() alone would also take " 80", "+80", "4_7811"
    or non-ASCII digits."""
    if not isinstance(text, str) or not PORT_RE.fullmatch(text):
        return None
    port = int(text)
    return port if MIN_PORT <= port <= MAX_PORT else None


PORT_ENV = os.environ.get("NPV_PORT", "")
PORT = parse_port(PORT_ENV) or DEFAULT_PORT
# CAVA asks PipeWire for this (non-existent) target in per-app mode, which
# also lets us find its capture stream among the nodes.
CAPTURE_TARGET = "nowplaying-viz-capture"
HERE = Path(__file__).resolve().parent
# one file per built-in preset; each lists only what differs from schema.json
PRESETS_DIR = HERE / "presets"
SCHEMA_FILE = HERE / "schema.json"
CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "nowplaying-viz"
CONFIG_FILE = CONFIG_DIR / "config.json"
CONFIG_VERSION = 3
# Bumped whenever the widget starts relying on a new message. Sent with the
# schema; a widget that expects more knows this helper is out of date (an
# old one still running after an update) and replaces or reports it.
PROTOCOL = 3
IDLE_EXIT_SECONDS = 60
# --service: started by systemd, stays up (CAVA still only runs while needed)
SERVICE = "--service" in sys.argv
COLOR_RE = re.compile(r"^#([0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
# our own messages are a few KB; anything bigger is not from the widget
MAX_MESSAGE = 256 * 1024
MAX_NAME = 128
MAX_APPS = 64
# saved presets; each one is a thumbnail in Design and part of every undo step
MAX_PRESETS = 100
# preset files (Import / Export in Design): a real one is a few KB
PRESET_FORMAT = "nowplaying-viz-preset"
MAX_PRESET_FILE = 256 * 1024
# 2: config v3 options (layout, per-element show); files below 2 are migrated on import
PRESET_FILE_VERSION = 2
MAX_PATH = 4096
# imported text options and list items are cut to this length
MAX_IMPORT_TEXT = 256
# bytes of bar frames a client may have queued before it skips frames (a
# second or so at 60 fps); a slow client then never holds up the others
BAR_BACKLOG = 64 * 1024
# seconds CAVA's config must stay unchanged before CAVA is restarted with it
CAVA_SETTLE = 0.4

clients = set()
state = {
    "config": {},
    # problems shown on the widget: {"code": ..., "detail": ...}
    "issues": [],
    "runtime": {},
    "last_client": time.monotonic(),
}
cava_proc = None
cava_key = None
stop_future = None


def log(*args):
    print("[npv]", *args, file=sys.stderr, flush=True)


def deep_merge(base, extra):
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def get_path(d, path, default=None):
    for k in path.split("."):
        if not isinstance(d, dict) or k not in d:
            return default
        d = d[k]
    return d


def set_path(d, path, value):
    keys = path.split(".")
    for k in keys[:-1]:
        if not isinstance(d.get(k), dict):
            d[k] = {}
        d = d[k]
    d[keys[-1]] = value


# ------------------------------------------------------------------ Schema --

# schema.json and the presets only change when the package is upgraded, but
# they were read on every slider step; keep them until their mtime changes.
# Callers must not modify what these return.
_json_cache = {}


def read_json_cached(path):
    mtime = path.stat().st_mtime_ns
    hit = _json_cache.get(path)
    if hit is None or hit[0] != mtime:
        hit = _json_cache[path] = (mtime, json.loads(path.read_text()))
    return hit[1]


def load_builtin_presets():
    return {f.stem: read_json_cached(f) for f in sorted(PRESETS_DIR.glob("*.json"))}


def load_schema():
    return read_json_cached(SCHEMA_FILE)


def schema_defaults(schema):
    out = {}
    for key, spec in schema["options"].items():
        set_path(out, key, copy.deepcopy(spec["default"]))
    return out


def schema_for_clients():
    """Options as an ordered list: QML turns JSON objects into maps sorted by key."""
    schema = load_schema()
    return {
        "version": schema["version"],
        "tabs": schema["tabs"],
        "groups": schema["groups"],
        "options": [dict(spec, key=key) for key, spec in schema["options"].items()],
    }


_INVALID = object()


def coerce(value, spec):
    """Returns the value fixed to fit spec (clamped), or _INVALID."""
    t = spec["type"]
    if t == "bool":
        return value if isinstance(value, bool) else _INVALID
    if t in ("int", "real"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return _INVALID
        if t == "int":
            value = int(round(value))
        lo, hi = spec.get("min"), spec.get("max")
        if lo is not None:
            value = max(lo, value)
        if hi is not None:
            value = min(hi, value)
        return value
    if t == "enum":
        return value if value in [v["value"] for v in spec["values"]] else _INVALID
    if t == "color":
        return value if isinstance(value, str) and COLOR_RE.match(value) else _INVALID
    if t == "colorOrAuto":
        ok = value == spec.get("auto") or (isinstance(value, str) and COLOR_RE.match(value))
        return value if ok else _INVALID
    if t == "colorList":
        ok = isinstance(value, list) and all(isinstance(c, str) and COLOR_RE.match(c) for c in value)
        return value if ok else _INVALID
    if t == "rect":  # [x, y, w, h] as fractions of the card; [] = from the template
        if value == []:
            return value
        ok = isinstance(value, list) and len(value) == 4 and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in value)
        if not ok:
            return _INVALID
        return [min(1, max(lo, v)) for v, lo in zip(value, (0, 0, 0.02, 0.02))]
    if t == "string":
        return value if isinstance(value, str) else _INVALID
    if t == "stringList":
        ok = isinstance(value, list) and all(isinstance(x, str) for x in value)
        return value if ok else _INVALID
    return value


def validate(eff, schema, issues):
    for key, spec in schema["options"].items():
        value = get_path(eff, key)
        fixed = coerce(value, spec)
        if fixed is _INVALID:
            used = copy.deepcopy(spec["default"])
            issues.append({"code": "invalid_option", "detail": key, "value": value, "used": used})
            set_path(eff, key, used)
        elif fixed != value:
            issues.append({"code": "out_of_range", "detail": key, "value": value, "used": fixed})
            set_path(eff, key, fixed)


def migrate(user):
    """Upgrades an older config.json in place, one version at a time.
    Returns True if it changed. Add a step here whenever an option is renamed
    or its meaning changes, and bump CONFIG_VERSION."""
    version = user.get("version", 0)
    if version == CONFIG_VERSION:
        return False
    presets = user.get("presets", {})
    sections = [user.get("overrides", {})] + (list(presets.values()) if isinstance(presets, dict) else [])
    sections = [sec for sec in sections if isinstance(sec, dict)]  # malformed ones are left for validation
    if version < 2:
        # panel.hideWhenNoPlayer (bool) became panel.whenIdle (enum). true was
        # the old default, so only an explicit false is carried over.
        for sec in sections:
            panel = sec.get("panel", {})
            if not isinstance(panel, dict):
                continue
            if panel.pop("hideWhenNoPlayer", True) is False:
                panel["whenIdle"] = "last"
    if version < 3:
        for sec in sections:
            migrate_design(sec)
    user["version"] = CONFIG_VERSION
    return True


# (section, key, seed name, old default): the text sizes the free layout replaced
_OLD_SIZES = (("header", "size", "header", 12), ("title", "size", "title", 16),
              ("subtitle", "size", "subtitle", 12), ("progress", "timeSize", "times", 11))


def migrate_design(sec):
    """v2 to v3 for one design section (overrides, a preset, an imported file):
    show flags move to per-element ones, custom text sizes become layout seeds."""
    def part(name):
        v = sec.get(name)
        return v if isinstance(v, dict) else {}

    def slot(name):  # a malformed (non-dict) value there is replaced
        if not isinstance(sec.get(name), dict):
            sec[name] = {}
        return sec[name]

    if part("subtitle").pop("showAlbum", True) is False:
        slot("album")["show"] = False
    if part("progress").pop("showTimes", True) is False:
        for name in ("elapsed", "total"):
            slot(name)["show"] = False
    # the times used to sit in the progress row: hiding the bar hid them too
    if part("progress").get("show") is False:
        for name in ("elapsed", "total"):
            slot(name).setdefault("show", False)
    seeds = {}
    for name, key, seed, default in _OLD_SIZES:
        size = part(name).pop(key, default)
        if size != default and isinstance(size, int) and not isinstance(size, bool):
            seeds[seed] = size
    if seeds:  # the templates size their text boxes from these, in every mode
        slot("layout")["seedTextSizes"] = seeds


def migrated_copy(design):
    design = copy.deepcopy(design)
    migrate_design(design)
    return design


def default_user_config():
    return {
        "version": CONFIG_VERSION,
        "preset": "lookas",
        "audio": {"apps": []},
        "overrides": {},
        "presets": {},
    }


def to_qml_colors(v):
    """JSON uses web-style #RRGGBBAA; Qt wants #AARRGGBB."""
    if isinstance(v, dict):
        return {k: to_qml_colors(x) for k, x in v.items()}
    if isinstance(v, list):
        return [to_qml_colors(x) for x in v]
    if isinstance(v, str) and len(v) == 9 and v.startswith("#"):
        try:
            int(v[1:], 16)
            return "#" + v[7:] + v[1:7]
        except ValueError:
            pass
    return v


def resolve_config(user, schema, builtin):
    """Pure: the effective config for an already migrated user config (before
    presetName and QML colours) and the issues found in it."""
    issues = []
    presets = deep_merge(builtin, user.get("presets", {}))
    name = user.get("preset", "lookas")
    if name not in presets:
        issues.append({"code": "preset_missing", "detail": name})
        name = "lookas"
    eff = deep_merge(schema_defaults(schema), presets[name])
    eff = deep_merge(eff, user.get("overrides", {}))
    eff["audio"] = deep_merge(eff.get("audio", {}), user.get("audio", {}))
    validate(eff, schema, issues)
    return eff, issues


def load_config():
    schema = load_schema()
    builtin = load_builtin_presets()
    if not CONFIG_FILE.exists():
        CONFIG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        write_user(default_user_config())
    try:
        user = json.loads(CONFIG_FILE.read_text())
    except (OSError, json.JSONDecodeError) as e:
        # keep the previous config so a typo doesn't blank the widget
        state["issues"] = [{"code": "config_parse", "detail": str(e)}]
        return None
    if migrate(user):
        write_user(user)
    eff, issues = resolve_config(user, schema, builtin)
    presets = deep_merge(builtin, user.get("presets", {}))
    name = user.get("preset", "lookas")
    if name not in presets:
        name = "lookas"
    defaults = schema_defaults(schema)
    eff["presetName"] = name
    eff["presetList"] = sorted(presets)
    eff["userPresets"] = sorted(user.get("presets", {}))
    state["web"] = copy.deepcopy(eff)
    # every preset as it looks on its own, for the thumbnails in Design; most
    # config changes (a slider in Design) leave them alone, so reuse them
    key = json.dumps([presets, sorted(user.get("presets", {})), defaults], sort_keys=True)
    if state.get("presets_key") != key:
        previews = []
        for pname in sorted(presets):
            pe = deep_merge(defaults, presets[pname])
            validate(pe, schema, [])
            previews.append({"name": pname, "user": pname in user.get("presets", {}), "config": pe})
        state["presets"] = previews
        state["presets_key"] = key
    state["issues"] = issues
    return to_qml_colors(eff)


class ConfigUnreadable(Exception):
    """config.json exists but can't be read as an object: nothing may write it."""


def read_user():
    """config.json for changing it; defaults only when there is no file yet.
    Raises ConfigUnreadable otherwise, so a typo is never overwritten."""
    try:
        user = json.loads(CONFIG_FILE.read_text())
    except FileNotFoundError:
        return default_user_config()
    except (OSError, ValueError) as e:
        raise ConfigUnreadable(str(e)) from e
    if not isinstance(user, dict):
        raise ConfigUnreadable("not a JSON object")
    return user


def write_private(path, text):
    """Atomic write readable only by us, so the watcher never sees half a file."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def write_user(user):
    write_private(CONFIG_FILE, json.dumps(user, indent=2, ensure_ascii=False) + "\n")


def save_user_audio(key, value):
    user = read_user()
    user.setdefault("audio", {})[key] = value
    write_user(user)


def save_user_apps(apps):
    apps = list(dict.fromkeys(str(a).lower()[:MAX_NAME] for a in apps))[:MAX_APPS] if isinstance(apps, list) else []
    save_user_audio("apps", apps)


# ------------------------------------------------------------ Edit session --
# The Design page applies changes live. While it is open the helper keeps a
# snapshot of the design so Cancel (or closing without Apply) can put it
# back, plus a history for Undo. Only design keys are covered: the Audio
# page saves immediately, like a normal toggle.

DESIGN_KEYS = ("preset", "overrides", "presets")
REVERT_GRACE = 1.5  # s; lets main.qml's commit (sent via Plasma's Apply) arrive
edit = {"owner": None, "snapshot": None, "history": [], "last_push": 0.0, "revert": None}


def design_of(user):
    return {k: copy.deepcopy(user.get(k)) for k in DESIGN_KEYS}


def restore_design(design):
    user = read_user()
    for k, v in design.items():
        if v is None:
            user.pop(k, None)
        else:
            user[k] = v
    write_user(user)


def begin_edit(ws):
    if edit["revert"]:  # inherit the closed editor's draft and its snapshot: the revert stays owed
        edit["revert"].cancel()
        edit.update(owner=ws, revert=None, last_push=0.0)
        return
    edit.update(owner=ws, snapshot=design_of(read_user()), history=[], last_push=0.0, revert=None)


def commit_edit():
    if edit["owner"] is not None:
        edit.update(snapshot=design_of(read_user()), history=[])
    if edit["revert"]:
        edit["revert"].cancel()
        edit.update(owner=None, snapshot=None, revert=None)


def push_history(kind, user=None):
    """Remember the design before a change; slider drags coalesce into one step.
    user: config.json as already read for this message, to read it only once."""
    now = time.monotonic()
    if kind == "setDesign" and now - edit["last_push"] < 0.8 and edit["history"]:
        edit["last_push"] = now
        return
    edit["history"].append(design_of(user if user is not None else read_user()))
    del edit["history"][:-50]
    edit["last_push"] = now


# ---------------------------------------------------------- preset files --
# Design can export the current design to a .json file and import one as a
# new user preset. The page only sends a path picked in a file dialog; the
# helper does the reading and writing, because QML can't touch files. A
# file may come from anyone, so nothing in it is trusted: only known,
# visible options with valid values are kept.

class PresetFileError(Exception):
    """code: what Design shows ("file_unreadable", "file_not_preset", ...)."""
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def check_path(path, suffix=None):
    """An absolute local path as given by the file dialog, or PresetFileError."""
    if (not isinstance(path, str) or not path or len(path) > MAX_PATH or "\0" in path
            or not os.path.isabs(path)):
        raise PresetFileError("file_bad_path")
    if suffix and not path.lower().endswith(suffix):
        raise PresetFileError("file_bad_path")
    return path


def design_options():
    """Options a preset may set: everything but the hidden ones (the app list
    and follow-the-player are personal, not part of a look). Includes the
    internal ones (layout rects), which the editor writes but no form shows."""
    return {k: spec for k, spec in load_schema()["options"].items() if not spec.get("hidden")}


def leaves(d, prefix="", depth=0):
    """Dotted paths of the non-dict values in d (at most 8 levels deep)."""
    if not isinstance(d, dict) or depth > 8:
        return
    for k, v in d.items():
        path = f"{prefix}{k}"
        if isinstance(v, dict):
            yield from leaves(v, path + ".", depth + 1)
        else:
            yield path


def clean_design(design):
    """(only the valid options of design, how many values were dropped).
    Text is cut to MAX_IMPORT_TEXT, lists to MAX_APPS items."""
    out = {}
    options = design_options()
    for key, spec in options.items():
        value = get_path(design, key, _INVALID)
        if value is _INVALID:
            continue
        if isinstance(value, str):
            value = value[:MAX_IMPORT_TEXT]
        elif isinstance(value, list):
            value = [x[:MAX_IMPORT_TEXT] if isinstance(x, str) else x for x in value[:MAX_APPS]]
        fixed = coerce(value, spec)
        if fixed is not _INVALID:
            set_path(out, key, fixed)
    dropped = sum(1 for path in leaves(design) if get_path(out, path, _INVALID) is _INVALID)
    return out, dropped


def preset_name(raw, fallback, taken):
    """A clean, free name: control characters removed, at most MAX_NAME, and
    " 2", " 3"... added when the name is a built-in or saved preset."""
    name = "".join(c for c in (raw if isinstance(raw, str) else "") if c.isprintable()).strip()[:64]
    if not name:
        name = "".join(c for c in fallback if c.isprintable()).strip()[:64] or "Imported"
    base, n = name, 2
    while name in taken:
        name = f"{base[:60]} {n}"
        n += 1
    return name


def read_preset_file(path):
    """{"name", "design"} from a preset file, or PresetFileError. Accepts our
    export format and a bare preset like presets/*.json."""
    path = check_path(path)
    try:
        # O_NONBLOCK: a FIFO would otherwise block the helper forever; it is
        # refused below anyway, like any file that isn't a regular file
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0))
    except OSError:
        raise PresetFileError("file_unreadable")
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PresetFileError("file_unreadable")
        with os.fdopen(fd, "rb", closefd=False) as f:
            raw = f.read(MAX_PRESET_FILE + 1)
    except OSError:
        raise PresetFileError("file_unreadable")
    finally:
        os.close(fd)
    if len(raw) > MAX_PRESET_FILE:
        raise PresetFileError("file_too_big")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise PresetFileError("file_not_json")
    if not isinstance(data, dict):
        raise PresetFileError("file_not_preset")
    if "format" in data:
        if data.get("format") != PRESET_FORMAT or not isinstance(data.get("design"), dict):
            raise PresetFileError("file_not_preset")
        design = data["design"]
        old = not (isinstance(data.get("version"), int) and data["version"] >= PRESET_FILE_VERSION)
        return {"name": data.get("name"), "design": migrated_copy(design) if old else design}
    return {"name": None, "design": migrated_copy(data) if has_v2_keys(data) else data}


def has_v2_keys(design):
    """A bare design with options config v3 replaced (re-migrating a v3 one
    would change it: progress.show false would hide the times)."""
    def part(name):
        v = design.get(name)
        return v if isinstance(v, dict) else {}
    return (any("size" in part(n) for n in ("title", "subtitle", "header"))
            or "timeSize" in part("progress") or "showTimes" in part("progress")
            or "showAlbum" in part("subtitle"))


def effective_design(user):
    """The design as it looks now (preset + overrides over the defaults),
    validated, with only what differs from the defaults: what Export saves."""
    schema = load_schema()
    presets = deep_merge(load_builtin_presets(), user.get("presets", {}))
    base = presets.get(user.get("preset", "lookas")) or presets.get("lookas", {})
    eff = deep_merge(deep_merge(schema_defaults(schema), base), user.get("overrides", {}))
    validate(eff, schema, [])
    out = {}
    for key, spec in design_options().items():
        value = get_path(eff, key)
        if value != spec["default"]:
            set_path(out, key, value)
    return out


def write_preset_file(path, user):
    """Saves the current design to path (must end in .json; an existing file
    there is replaced only if it is a regular file). Returns the name saved
    in the file, or raises PresetFileError."""
    path = check_path(path, ".json")
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        st = None
    except OSError:
        raise PresetFileError("file_unwritable")
    if st is not None and not stat.S_ISREG(st.st_mode):
        raise PresetFileError("file_unwritable")
    name = user.get("preset", "lookas")
    doc = {"format": PRESET_FORMAT, "version": PRESET_FILE_VERSION, "name": name, "design": effective_design(user)}
    folder = os.path.dirname(path)
    try:
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".npv-preset-", suffix=".tmp")
    except OSError:
        raise PresetFileError("file_unwritable")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
        # a file to share: readable by others, like any document
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise PresetFileError("file_unwritable")
    return name


def edit_state(user=None):
    dirty = edit["snapshot"] is not None and design_of(user if user is not None else read_user()) != edit["snapshot"]
    return {"type": "editState", "dirty": dirty, "canUndo": bool(edit["history"])}


def end_edit_later(ws):
    """The Design page went away: revert unless the edit gets committed."""
    if edit["owner"] is not ws:
        return

    def revert():
        try:
            if edit["snapshot"] is not None and design_of(read_user()) != edit["snapshot"]:
                log("settings closed without Apply: reverting the design")
                restore_design(edit["snapshot"])
        except ConfigUnreadable as e:
            log("settings closed without Apply, but config.json can't be read: not reverting:", e)
        finally:  # even if the write failed: never leave a dead owner behind
            edit.update(owner=None, snapshot=None, history=[], revert=None)

    edit["revert"] = asyncio.get_running_loop().call_later(REVERT_GRACE, revert)


def apply_design(msg, user=None):
    """Changes coming from the Design settings page. Writes user (or a fresh
    read of config.json) with the change applied. Returns an error code for
    the page when the change was refused, else None."""
    if user is None:
        user = read_user()
    kind = msg.get("type")
    overrides = user.setdefault("overrides", {})
    if kind == "setDesign":
        # only known options with valid values reach config.json
        options = load_schema()["options"]
        changes = msg.get("changes")
        for path, value in (changes.items() if isinstance(changes, dict) else []):
            spec = options.get(path)
            if spec is None:
                continue
            fixed = coerce(value, spec)
            if fixed is not _INVALID:
                set_path(overrides, path, fixed)
    elif kind == "setPreset":
        user["preset"] = str(msg.get("name", "lookas"))[:MAX_NAME]
        # bar settings belong to the preset; keep panel tweaks like hidden header
        overrides.pop("bars", None)
    elif kind == "resetDesign":
        user["overrides"] = {}
    elif kind == "savePreset":
        name = str(msg.get("name", "")).strip()
        if not name or len(name) > MAX_NAME:
            return
        if name not in user.get("presets", {}) and len(user.get("presets", {})) >= MAX_PRESETS:
            # overwriting one still works; existing presets are never dropped
            return "preset_limit"
        presets = deep_merge(load_builtin_presets(), user.get("presets", {}))
        base = presets.get(user.get("preset", "lookas"), {})
        user.setdefault("presets", {})[name] = deep_merge(base, overrides)
        user["preset"] = name
        user["overrides"] = {}
    elif kind == "importPreset":
        # msg["design"] is cleaned here whatever its source
        design, _ = clean_design(msg.get("design") if isinstance(msg.get("design"), dict) else {})
        presets = user.setdefault("presets", {})
        if len(presets) >= MAX_PRESETS:
            return "preset_limit"
        name = preset_name(msg.get("name"), "Imported", set(load_builtin_presets()) | set(presets))
        presets[name] = design
        user["preset"] = name
        # shown as its author made it; Undo / Cancel bring the old design back
        user["overrides"] = {}
        msg["savedAs"] = name
    elif kind == "deletePreset":
        name = str(msg.get("name", ""))
        user.get("presets", {}).pop(name, None)
        if user.get("preset") == name:
            user["preset"] = "lookas"
    write_user(user)


# --------------------------------------------------------------- WebSocket --
# Minimal RFC 6455 server on the standard library only, so a Python package
# update can never break the widget.

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class WsClosed(Exception):
    pass


def ws_frame(opcode, payload):
    n = len(payload)
    if n < 126:
        head = struct.pack("!BB", 0x80 | opcode, n)
    elif n < 65536:
        head = struct.pack("!BBH", 0x80 | opcode, 126, n)
    else:
        head = struct.pack("!BBQ", 0x80 | opcode, 127, n)
    return head + payload


class WsConn:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.closed = False
        self.lock = asyncio.Lock()
        # None = everything; the settings pages only ask for config/schema
        self.topics = None
        # Identity of the player picked in this widget's menu ("" = automatic)
        # and the player this client is shown, for its controls
        self.pinned = ""
        self.media_player = None

    async def handshake(self):
        head = await asyncio.wait_for(self.reader.readuntil(b"\r\n\r\n"), 5)
        headers = {}
        for line in head.decode("latin-1").split("\r\n")[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        key = headers.get("sec-websocket-key")
        status = head.split(b" ", 2)[:2] == [b"GET", b"/status"]
        if not key and not status:
            raise WsClosed("not a websocket request")
        # Browsers always send Origin and Qt's WebSocket never does: this keeps
        # web pages (and DNS rebinding) from talking to the helper.
        if "origin" in headers or headers.get("host") not in (f"{HOST}:{PORT}", f"localhost:{PORT}"):
            self.writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await self.writer.drain()
            raise WsClosed("rejected origin " + headers.get("origin", "") + " host " + headers.get("host", ""))
        if status:
            # read-only: never subscribes, so it can't start CAVA or make links
            body = json.dumps(status_snapshot()).encode()
            self.writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                              b"Connection: close\r\nContent-Length: %d\r\n\r\n" % len(body) + body)
            await self.writer.drain()
            raise WsClosed("status")
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        self.writer.write(("HTTP/1.1 101 Switching Protocols\r\n"
                           "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                           f"Sec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        await self.writer.drain()

    async def _frame(self, opcode, payload):
        async with self.lock:
            if self.closed:
                raise WsClosed()
            self.writer.write(ws_frame(opcode, payload))
            await self.writer.drain()

    def send_nowait(self, frame):
        """Queues a ready-made frame without waiting; False (frame dropped)
        while more than BAR_BACKLOG bytes are still waiting to go out. A whole
        frame is written at once, so it can't end up inside another one."""
        transport = self.writer.transport
        if self.closed or transport.is_closing() or transport.get_write_buffer_size() > BAR_BACKLOG:
            return False
        self.writer.write(frame)
        return True

    async def send(self, text):
        await self._frame(0x1, text.encode())

    async def recv(self):
        message = b""
        while True:
            b1, b2 = await self.reader.readexactly(2)
            opcode, masked, n = b1 & 0x0F, b2 & 0x80, b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", await self.reader.readexactly(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", await self.reader.readexactly(8))[0]
            if len(message) + n > MAX_MESSAGE:
                raise WsClosed("message too big")
            mask = await self.reader.readexactly(4) if masked else b"\0\0\0\0"
            data = await self.reader.readexactly(n)
            if masked and n:
                full = (mask * (n // 4 + 1))[:n]
                data = (int.from_bytes(data, "big") ^ int.from_bytes(full, "big")).to_bytes(n, "big")
            if opcode == 0x8:
                raise WsClosed()
            if opcode == 0x9:
                await self._frame(0xA, bytes(data))
                continue
            if opcode == 0xA:
                continue
            message += data
            if b1 & 0x80:
                return message.decode(errors="replace")

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return await self.recv()
        except (WsClosed, asyncio.IncompleteReadError, ConnectionError):
            raise StopAsyncIteration

    def close(self):
        self.closed = True
        try:
            self.writer.close()
        except Exception:
            pass


# ---------------------------------------------------------------- PipeWire --

def run(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True)
    except OSError as e:  # program not installed or not executable
        return subprocess.CompletedProcess(cmd, 127, "", f"{cmd[0]}: {e}")


def pw_dump():
    r = run(["pw-dump"])
    if r.returncode != 0:
        return []
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        return []


def app_key(props):
    return (props.get("application.process.binary") or props.get("application.name") or "").lower()


def icon_name(name):
    """Theme icon names only: a path or URL here would make the settings page
    load whatever file or address an app puts in its stream properties."""
    return name if re.fullmatch(r"[\w.+-]{1,128}", name) else ""


def list_audio_apps(objs):
    """Applications currently producing audio, one entry per app."""
    apps = {}
    for o in objs:
        if o.get("type") != "PipeWire:Interface:Node":
            continue
        p = (o.get("info") or {}).get("props") or {}
        if p.get("media.class") != "Stream/Output/Audio":
            continue
        key = app_key(p)
        if not key or key == "cava":
            continue
        apps.setdefault(key, {
            "id": key,
            "name": p.get("application.name") or key,
            "icon": icon_name(p.get("application.icon-name") or p.get("application.process.binary") or ""),
        })
    return list(apps.values())


def remove_legacy_sink():
    """Versions before 0.2 routed audio through a null sink that showed up in
    the system sound menu; unload it if it is still around."""
    r = run(["pactl", "list", "short", "modules"])
    for line in r.stdout.splitlines():
        if "module-null-sink" in line and "sink_name=nowplaying_viz" in line:
            run(["pactl", "unload-module", line.split()[0]])


def sync_links(wanted):
    """Per-app audio: link the streams for which wanted(props) is true (see
    link_filter) straight into CAVA's capture stream and drop every other link
    into it (WirePlumber's fallback link to the default microphone included).
    No virtual device is created."""
    objs = pw_dump()
    nodes, ports, links = {}, {}, []
    for o in objs:
        t, info = o.get("type"), o.get("info") or {}
        p = info.get("props") or {}
        if t == "PipeWire:Interface:Node":
            nodes[o["id"]] = p
        elif t == "PipeWire:Interface:Port":
            ports[o["id"]] = (info.get("direction"), p)
        elif t == "PipeWire:Interface:Link":
            links.append((info.get("output-port-id"), info.get("input-port-id")))
    capture = {i for i, p in nodes.items() if p.get("target.object") == CAPTURE_TARGET}
    if not capture:
        return
    cava_in = {}
    for pid, (d, p) in ports.items():
        if d == "input" and p.get("node.id") in capture:
            cava_in.setdefault(p.get("audio.channel"), []).append(pid)
    desired = set()
    for pid, (d, p) in ports.items():
        if d != "output":
            continue
        node = nodes.get(p.get("node.id"))
        if not node or node.get("media.class") != "Stream/Output/Audio" or not wanted(node):
            continue
        ch = p.get("audio.channel")
        if ch in cava_in:
            targets = cava_in[ch]
        elif ch == "MONO":
            targets = [t for ts in cava_in.values() for t in ts]
        elif "MONO" in cava_in:
            # CAVA with a mono input (channels=mono): PipeWire mixes every channel linked into it
            targets = cava_in["MONO"]
        else:
            targets = []
        for t in targets:
            desired.add((pid, t))
    existing = set(links)
    capture_ports = {t for ts in cava_in.values() for t in ts}
    for out, inp in existing - desired:
        if inp in capture_ports:
            run(["pw-link", "-d", str(out), str(inp)])
    for out, inp in desired - existing:
        run(["pw-link", str(out), str(inp)])


# ------------------------------------------------------------ MPRIS (D-Bus) --
# Fallback used only when Plasma's private MPRIS QML module can't be loaded.

MPRIS_PATH = "/org/mpris/MediaPlayer2"
# MPRIS LoopStatus values, in the order the repeat button cycles through them
LOOP_STATUSES = ("None", "Playlist", "Track")


def busctl(verb, *args, fmt=()):
    """busctl command line. "--" after the verb: bus names, track ids and other
    values come from the players, and busctl would take one starting with "-"
    (e.g. a track id "--address=...") as an option."""
    return ["busctl", "--user", *fmt, verb, "--", *args]


def busctl_json(verb, *args):
    r = run(busctl(verb, *args, fmt=("--json=short",)))
    out = []
    for line in r.stdout.splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            pass
    return out


def busctl_prop(name, iface, prop, default=None):
    res = busctl_json("get-property", name, MPRIS_PATH, iface, prop)
    return res[0]["data"] if res else default


def busctl_all(name, iface):
    """Every property of iface in one call: {name: value}, {} if it fails."""
    res = busctl_json("call", name, MPRIS_PATH, "org.freedesktop.DBus.Properties", "GetAll", "s", iface)
    try:
        return {k: v["data"] for k, v in res[0]["data"][0].items()}
    except (IndexError, KeyError, TypeError, AttributeError):
        return {}


def mpris_names():
    names = busctl_json("call", "org.freedesktop.DBus", "/org/freedesktop/DBus",
                        "org.freedesktop.DBus", "ListNames")
    return [n for n in (names[0]["data"][0] if names else []) if n.startswith("org.mpris.MediaPlayer2.")]


def bus_pid(bus):
    pid = busctl_json("call", "org.freedesktop.DBus", "/org/freedesktop/DBus",
                      "org.freedesktop.DBus", "GetConnectionUnixProcessID", "s", bus)
    return pid[0]["data"][0] if pid else None


def pick_player(players, pinned=""):
    """The player to show: the one the user picked in the widget's menu
    (pinned, an Identity) while it is open, else playing and preferred, then
    playing, then preferred, then any. Each player needs "bus", "identity"
    and "playing". Same order as ui/players.js."""
    pinned = pinned.lower() if isinstance(pinned, str) else ""
    preferred = [p.lower() for p in state["config"].get("panel", {}).get("preferredPlayers", [])]
    is_pref = lambda p: any(x in (p["identity"] + " " + p["bus"]).lower() for x in preferred)
    is_pinned = lambda p: bool(pinned) and (p["identity"] or "").lower() == pinned
    for test in (is_pinned, lambda p: p["playing"] and is_pref(p), lambda p: p["playing"], is_pref, lambda p: True):
        for p in players:
            if test(p):
                return p
    return None


def player_stream(props, pid, ident):
    """True if a PipeWire stream belongs to the player with this PID or
    (lower-case) Identity. Chromium/Electron players register MPRIS as
    "chromium.instanceN", so the PID or the stream's app name is what ties
    them together."""
    name = (props.get("application.name") or "").lower()
    binary = (props.get("application.process.binary") or "").lower()
    same_process = pid is not None and props.get("application.process.id") == pid
    same_name = bool(name) and (name == ident or re.search(rf"\b{re.escape(name)}\b", ident))
    return bool(same_process or same_name or (binary and binary == ident))


def active_player():
    """(pid, lower-case identity) of the player the widget most likely shows,
    for audio.followPlayer; None when there is no player."""
    iface = "org.mpris.MediaPlayer2.Player"
    players = [{
        "bus": n,
        "identity": busctl_prop(n, "org.mpris.MediaPlayer2", "Identity", n.split(".")[-1]),
        "playing": busctl_prop(n, iface, "PlaybackStatus", "") == "Playing",
    } for n in mpris_names()]
    p = pick_player(players, state.get("pinned_player", ""))
    return (bus_pid(p["bus"]), (p["identity"] or "").lower()) if p else None


# link_loop runs every second; asking D-Bus for the active player costs a few
# processes, so the answer is reused for a while (a player switch is followed
# within PLAYER_TTL seconds)
PLAYER_TTL = 3
followed = {"at": None, "player": None}


def followed_player():
    now = time.monotonic()
    if followed["at"] is None or now - followed["at"] >= PLAYER_TTL:
        followed.update(at=now, player=active_player())
    return followed["player"]


def forget_followed_player():
    followed["at"] = None


def player_props(name, iface):
    """All the properties of one MPRIS interface as a getter. GetAll is one
    process instead of one per property; players whose GetAll fails get the
    properties one by one, as before."""
    props = busctl_all(name, iface)
    if props:
        return lambda prop, default: props.get(prop, default)
    return lambda prop, default: busctl_prop(name, iface, prop, default)


def media_of(n, root, player):
    """The "media" message data for player n; root and player come from player_props()."""
    meta = player("Metadata", {})
    meta = {k: v.get("data") for k, v in meta.items() if isinstance(v, dict)} if isinstance(meta, dict) else {}
    artist = meta.get("xesam:artist") or []
    can_control = bool(player("CanControl", False))
    # None when the player doesn't have the property (Firefox, Chromium): the
    # widget then shows no shuffle / repeat button for it
    shuffle = player("Shuffle", None)
    loop = player("LoopStatus", None)
    return {
        "bus": n,
        "track": meta.get("xesam:title") or "",
        "artist": ", ".join(artist) if isinstance(artist, list) else str(artist),
        "album": meta.get("xesam:album") or "",
        "artUrl": meta.get("mpris:artUrl") or "",
        "length": meta.get("mpris:length") or 0,
        "identity": root("Identity", n.split(".")[-1]),
        "position": player("Position", 0),
        "rate": player("Rate", 1) or 1,
        "playing": player("PlaybackStatus", "") == "Playing",
        "trackId": meta.get("mpris:trackid") or "/org/mpris/MediaPlayer2/TrackList/NoTrack",
        "canControl": can_control,
        "canPlayPause": can_control and bool(player("CanPause", False) or player("CanPlay", False)),
        "canGoNext": bool(player("CanGoNext", False)),
        "canGoPrevious": bool(player("CanGoPrevious", False)),
        "canSeek": bool(player("CanSeek", False)),
        "canRaise": bool(root("CanRaise", False)),
        "shuffle": shuffle if isinstance(shuffle, bool) else None,
        "loop": loop if loop in LOOP_STATUSES else None,
    }


def read_players():
    return [media_of(n, player_props(n, "org.mpris.MediaPlayer2"), player_props(n, "org.mpris.MediaPlayer2.Player"))
            for n in mpris_names()]


def read_media():
    state["media_player"] = pick_player(read_players())
    return state["media_player"]


def player_list(players):
    """What the widget's menu needs to list the open players."""
    return [{"identity": p["identity"], "playing": p["playing"]} for p in players]


def media_action(action, value, player=None):
    """Player controls for the D-Bus fallback (same actions as MprisSource.qml).
    player: the one this client shows (its own pick), else the global pick."""
    p = player or state.get("media_player")
    if not p:
        return
    iface = "org.mpris.MediaPlayer2.Player"
    call = busctl("call", p["bus"], MPRIS_PATH)
    if action in ("playPause", "next", "previous"):
        method = {"playPause": "PlayPause", "next": "Next", "previous": "Previous"}[action]
        run(call + [iface, method])
    elif action == "raise":
        run(call + ["org.mpris.MediaPlayer2", "Raise"])
    elif (action == "seek" and isinstance(value, (int, float)) and not isinstance(value, bool)
          and str(p["trackId"]).startswith("/")):
        # SetPosition needs an object path; anything else would be refused anyway
        run(call + [iface, "SetPosition", "ox", p["trackId"], str(max(0, int(value)))])
    elif action == "volume" and isinstance(value, (int, float)) and not isinstance(value, bool):
        change_volume(p["bus"], p["identity"], float(value))
    # only players that have the property, and only the values MPRIS defines:
    # the value is typed for busctl, never passed through as given
    elif action == "shuffle" and isinstance(value, bool) and p.get("shuffle") is not None and p.get("canControl"):
        run(busctl("set-property", p["bus"], MPRIS_PATH, iface, "Shuffle", "b", "true" if value else "false"))
    elif action == "loop" and value in LOOP_STATUSES and p.get("loop") is not None and p.get("canControl"):
        run(busctl("set-property", p["bus"], MPRIS_PATH, iface, "LoopStatus", "s", value))


def find_player_bus(identity):
    """MPRIS bus name of the player with this Identity (Plasma's module doesn't expose it)."""
    for n in mpris_names():
        if busctl_prop(n, "org.mpris.MediaPlayer2", "Identity", None) == identity:
            return n
    return None


def change_volume(bus, identity, delta):
    """Player volume by delta (-1..1). Uses MPRIS Volume when the player has a
    writable one (Firefox/Zen do); many players don't (Liner and other
    Chromium/Electron apps), so then the app's own PipeWire streams are
    changed instead, like Plasma's volume mixer does."""
    delta = max(-1.0, min(1.0, delta))
    iface = "org.mpris.MediaPlayer2.Player"
    intro = run(busctl("introspect", bus, MPRIS_PATH, iface)).stdout
    if re.search(r"^\.Volume\s+property\s+d\s.*\bwritable\b", intro, re.M):
        vol = busctl_prop(bus, iface, "Volume", None)
        if isinstance(vol, (int, float)):
            new = min(1.0, max(0.0, vol + delta))
            run(busctl("set-property", bus, MPRIS_PATH, iface, "Volume", "d", str(new)))
            return
    pid = bus_pid(bus)
    ident = (identity or "").lower()
    step = f"{abs(delta) * 100:.0f}%{'+' if delta > 0 else '-'}"
    for o in pw_dump():
        props = (o.get("info") or {}).get("props") or {}
        if o.get("type") != "PipeWire:Interface:Node" or props.get("media.class") != "Stream/Output/Audio":
            continue
        if player_stream(props, pid, ident):
            run(["wpctl", "set-volume", "-l", "1.0", str(o["id"]), step])


async def media_loop():
    """Once a second while a widget is in D-Bus mode: every client gets the
    player it pinned in its menu (or the automatic pick) and the list of open
    players for that menu."""
    while True:
        if state.get("media_wanted") and clients and state["config"]:
            await send_media(await asyncio.to_thread(read_players))
        await asyncio.sleep(1)


async def send_media(players):
    state["media_player"] = pick_player(players)
    names = player_list(players)
    dead = []
    for ws in list(clients):
        if ws.topics is not None and "media" not in ws.topics:
            continue
        ws.media_player = pick_player(players, ws.pinned)
        try:
            await asyncio.wait_for(ws.send(json.dumps(
                {"type": "media", "data": ws.media_player, "players": names})), 1)
        except Exception:
            dead.append(ws)
    for ws in dead:
        clients.discard(ws)


# -------------------------------------------------------------------- CAVA --

def cava_config(cfg):
    a, b = cfg.get("audio", {}), cfg.get("bars", {})
    source = CAPTURE_TARGET if a.get("apps") or a.get("followPlayer") else "auto"
    lines = [
        "[general]",
        f"framerate={int(b.get('framerate', 60))}",
        f"bars={int(b.get('count', 24))}",
        f"lower_cutoff_freq={int(a.get('lowCutoff', 50))}",
        f"higher_cutoff_freq={int(a.get('highCutoff', 12000))}",
        f"autosens={0 if a.get('autoSensitivity') is False else 1}",
        f"sensitivity={int(a.get('sensitivity', 100))}",
        "sleep_timer=0",
        "[input]",
        "method=pipewire",
        f"source={source}",
        # no "recording" indicator in the system tray for our capture stream
        "virtual=1",
        "[output]",
        "method=raw",
        "raw_target=/dev/stdout",
        "data_format=ascii",
        "ascii_max_range=1000",
        f"channels={'stereo' if b.get('stereo') else 'mono'}",
        "mono_option=average",
        "[smoothing]",
        f"noise_reduction={int(a.get('noiseReduction', 77))}",
        f"monstercat={1 if b.get('monstercat') else 0}",
    ]
    # CAVA spreads these multipliers over the bars, bass to treble; left out
    # when flat so the default config stays exactly as it was
    eq = a.get("eq", {})
    gains = [eq.get(k, 1) for k in ("bass", "mid", "treble")]
    if any(g != 1 for g in gains):
        lines.append("[eq]")
        lines += [f"{i}={float(g):.2f}" for i, g in enumerate(gains, 1)]
    return "\n".join(lines) + "\n"


def bar_clients():
    return [ws for ws in clients if ws.topics is None or "bars" in ws.topics]


def note_bars(line):
    """What CAVA last wrote, for /status: 'B' + ';'-separated heights."""
    state["bars_peak"] = max((int(v) for v in line[1:].split(";") if v.isascii() and v.isdigit()), default=0)
    state["bars_at"] = time.monotonic()


def status_snapshot():
    at = state.get("bars_at")
    return {"protocol": PROTOCOL, "service": SERVICE, "clients": len(clients),
            "barClients": len(bar_clients()),
            "cava": {"running": cava_proc is not None and cava_proc.returncode is None,
                     "peak": state.get("bars_peak") if at else None,
                     "age": time.monotonic() - at if at else None}}


def send_bars(line):
    """Bar frames go out without waiting on anybody, and an unchanged frame
    (CAVA keeps sending zeros during silence) isn't sent again."""
    if line == state.get("last_bars"):
        return
    state["last_bars"] = line
    frame = ws_frame(0x1, line.encode())
    for ws in bar_clients():
        ws.send_nowait(frame)


async def broadcast(msg, topic):
    dead = []
    for ws in list(clients):
        if ws.topics is not None and topic not in ws.topics:
            continue
        try:
            await asyncio.wait_for(ws.send(msg), 1)
        except Exception:
            dead.append(ws)
    for ws in dead:
        clients.discard(ws)


async def set_error(code, detail=""):
    """Runtime problem with CAVA; code None clears it."""
    new = {"code": code, "detail": detail} if code else None
    if state["runtime"].get("cava") != new:
        state["runtime"]["cava"] = new
        await send_config()


async def cava_loop():
    global cava_proc, cava_key
    while True:
        cfg = state["config"]
        # CAVA only runs while some widget wants bars
        if not cfg or not bar_clients():
            await asyncio.sleep(0.5)
            continue
        conf = cava_config(cfg)
        cava_key = conf
        conf_path = CONFIG_DIR / ".cava.conf"
        write_private(conf_path, conf)
        started = time.monotonic()
        try:
            cava_proc = await asyncio.create_subprocess_exec(
                "cava", "-p", str(conf_path),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        except FileNotFoundError:
            await set_error("cava_missing")
            await asyncio.sleep(10)
            continue
        if per_app_audio():
            # drop WirePlumber's fallback link (the default mic) right away,
            # linking the player that is active now
            forget_followed_player()
            asyncio.get_running_loop().call_later(
                0.3, lambda: asyncio.ensure_future(asyncio.to_thread(sync_now)))
        got_data = False
        try:
            async for line in cava_proc.stdout:
                if not bar_clients():
                    break
                if not got_data:
                    got_data = True
                    await set_error(None)
                bars = "B" + line.decode().strip().rstrip(";")
                note_bars(bars)
                send_bars(bars)
                # send_bars never awaits: let the other tasks run between frames
                await asyncio.sleep(0)
        finally:
            if cava_proc.returncode is None:
                cava_proc.kill()
            await cava_proc.wait()
            err = (await cava_proc.stderr.read()).decode().strip()
            if err and cava_key == conf:
                log("cava:", err)
                if not got_data:
                    await set_error("cava_error", err.splitlines()[-1][:120])
        # back off if CAVA keeps dying right away
        await asyncio.sleep(0.3 if time.monotonic() - started > 5 else 3)


def restart_cava_if_needed(now=None):
    """Restarts CAVA once its config has changed and then stayed the same for
    CAVA_SETTLE seconds. Each restart blanks the bars for a moment, so a
    slider dragged in Design restarts it once, when it stops, instead of on
    every step. Called on every tick of the config watcher."""
    now = time.monotonic() if now is None else now
    if not (cava_proc and cava_proc.returncode is None):
        state.pop("cava_pending", None)
        return
    want = cava_config(state["config"])
    if want == cava_key:
        state.pop("cava_pending", None)
        return
    pending = state.get("cava_pending")
    if not pending or pending[0] != want:
        state["cava_pending"] = (want, now)
    elif now - pending[1] >= CAVA_SETTLE:
        state.pop("cava_pending", None)
        cava_proc.terminate()


async def send_config(ws=None):
    issues = state["issues"] + [v for v in state["runtime"].values() if v]
    msg = json.dumps({"type": "config", "data": state["config"], "web": state.get("web", {}), "issues": issues})
    previews = json.dumps({"type": "presets", "data": state.get("presets", [])})
    if ws:
        await ws.send(msg)
        if ws.topics is not None and "presets" in ws.topics:
            await ws.send(previews)
    else:
        await broadcast(msg, "config")
        # the thumbnails are the biggest message and rarely change; new
        # subscribers get them on subscribe
        if previews != state.get("presets_sent"):
            state["presets_sent"] = previews
            await broadcast(previews, "presets")


async def config_watch_loop():
    mtime = None
    while True:
        try:
            m = CONFIG_FILE.stat().st_mtime if CONFIG_FILE.exists() else None
        except OSError:
            m = None
        if m != mtime or not state["config"]:
            mtime = m
            try:
                cfg = load_config()
            except Exception as e:
                # a broken config.json must never stop the watcher
                log("config:", repr(e))
                state["issues"] = [{"code": "config_parse", "detail": type(e).__name__}]
                cfg = None
            if cfg is not None:
                state["config"] = cfg
            await send_config()
            mtime = CONFIG_FILE.stat().st_mtime if CONFIG_FILE.exists() else None
        restart_cava_if_needed()
        await asyncio.sleep(0.5)


def audio_config():
    return state["config"].get("audio", {}) if state["config"] else {}


def per_app_audio():
    a = audio_config()
    return bool(a.get("followPlayer") or a.get("apps"))


def link_filter():
    """Which streams CAVA listens to: the active player's when following it
    (nothing while there is no player), else the selected apps."""
    a = audio_config()
    if a.get("followPlayer"):
        player = followed_player()
        return (lambda props: player_stream(props, *player)) if player else (lambda props: False)
    apps = {x.lower() for x in a.get("apps", [])}
    return lambda props: app_key(props) in apps


def sync_now():
    sync_links(link_filter())


async def link_loop():
    # only does work while CAVA runs in per-app mode (i.e. a widget is open)
    while True:
        if cava_proc and cava_proc.returncode is None and per_app_audio():
            await asyncio.to_thread(sync_now)
        await asyncio.sleep(1)


async def idle_loop(stop):
    while True:
        await asyncio.sleep(5)
        if clients:
            state["last_client"] = time.monotonic()
        elif not SERVICE and time.monotonic() - state["last_client"] > IDLE_EXIT_SECONDS:
            log("no widgets connected, exiting")
            stop.set_result(None)
            return


# ------------------------------------------------------------- Local users --
# 127.0.0.1 is shared by every user of the machine. The kernel knows who owns
# each TCP socket, so connections from other users are refused without the
# widget having to send anything (a token would need a file read from QML).

PROC_NET_TCP = "/proc/net/tcp"


def proc_addr(addr):
    """("127.0.0.1", 47811) as /proc/net/tcp writes it: the IPv4 address as a
    native-endian 32-bit number, then the port, both in hex."""
    ip, port = addr[:2]
    return f"{struct.unpack('=I', socket.inet_aton(ip))[0]:08X}:{port:04X}"


def socket_uid(local, remote, listening=False):
    """UID owning the TCP socket local -> remote (remote ignored when
    listening), None if there is no such socket or /proc can't be read."""
    want = proc_addr(local)
    other = None if listening else proc_addr(remote)
    try:
        lines = Path(PROC_NET_TCP).read_text().splitlines()[1:]
    except OSError:
        return None
    for line in lines:
        f = line.split()
        if len(f) < 8 or f[1] != want:
            continue
        if (f[3] == "0A") if listening else (f[2] == other):
            return int(f[7])
    return None


def peer_is_us(writer):
    """True if the client end of this connection belongs to our user."""
    peer, ours = writer.get_extra_info("peername"), writer.get_extra_info("sockname")
    # the client's socket goes from its port to ours
    uid = socket_uid(peer, ours) if peer and ours else None
    if uid != os.getuid():
        log("refused a connection from", "an unknown user" if uid is None else f"uid {uid}")
        return False
    return True


async def accept(reader, writer):
    ws = WsConn(reader, writer)
    if not peer_is_us(writer):
        ws.close()
        return
    try:
        await ws.handshake()
    except Exception:
        ws.close()
        return
    try:
        await handler(ws)
    except (ConnectionError, WsClosed, asyncio.IncompleteReadError):
        pass  # the other side went away; nothing to clean up beyond close()
    finally:
        ws.close()


async def handler(ws):
    clients.add(ws)
    # a new widget has no bars yet: send the next frame even if unchanged
    state["last_bars"] = None
    try:
        await ws.send(json.dumps({"type": "schema", "data": schema_for_clients(),
                                  "protocol": PROTOCOL, "service": SERVICE}))
        await send_config(ws)
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(msg, dict):
                continue
            try:
                await on_message(ws, msg)
            except ConfigUnreadable as e:
                # the page's change is dropped; the widget already shows config_parse
                log(f"config.json can't be read, {msg.get('type')} not saved:", e)
                if msg.get("type") in DESIGN_MESSAGES:
                    await ws.send(json.dumps({"type": "editState", "dirty": False, "error": "config_unreadable",
                                              "canUndo": edit["owner"] is ws and bool(edit["history"])}))
                if msg.get("type") in ("exportPreset", "importPreset"):
                    await ws.send(json.dumps({"type": "presetFile", "op": msg["type"].removesuffix("Preset"),
                                              "error": "config_unreadable"}))
    finally:
        clients.discard(ws)
        end_edit_later(ws)
        state["last_client"] = time.monotonic()


DESIGN_MESSAGES = ("setDesign", "setPreset", "resetDesign", "savePreset", "deletePreset", "importPreset",
                   "beginEdit", "commitEdit", "undo")


async def on_message(ws, msg):
    # commitEdit is exempt: Plasma's Apply sends it from the widget's connection, not the owner's.
    # A pending revert means the owner's connection is gone: only beginEdit may take over then;
    # any other write would be silently overwritten by the revert.
    if (msg.get("type") in DESIGN_MESSAGES and msg["type"] != "commitEdit"
            and edit["owner"] is not None and edit["owner"] is not ws
            and not (msg["type"] == "beginEdit" and edit["revert"] is not None)):
        await ws.send(json.dumps({"type": "editBusy"}))
    elif msg.get("type") == "listApps":
        apps = await asyncio.to_thread(lambda: list_audio_apps(pw_dump()))
        await ws.send(json.dumps({"type": "apps", "data": apps}))
    elif msg.get("type") == "quit" and not SERVICE:
        log("handing over to the systemd service")
        stop_future.done() or stop_future.set_result(None)
    elif msg.get("type") == "subscribe":
        ws.topics = set(msg.get("topics") or [])
        state["last_bars"] = None
        if "presets" in ws.topics:
            await ws.send(json.dumps({"type": "presets", "data": state.get("presets", [])}))
    elif msg.get("type") == "wantMedia":
        state["media_wanted"] = True
    elif msg.get("type") == "pinPlayer" and isinstance(msg.get("identity"), str):
        # the widget's choice in its menu; the audio follows the last
        # one picked by any widget (there is only one CAVA)
        ws.pinned = msg["identity"][:MAX_NAME]
        if state.get("pinned_player") != ws.pinned:
            state["pinned_player"] = ws.pinned
            forget_followed_player()
    elif msg.get("type") == "mediaAction" and msg.get("action") in (
            "playPause", "next", "previous", "raise", "seek", "volume", "shuffle", "loop"):
        identity = msg.get("identity")
        value = msg.get("value")
        if (msg["action"] == "volume" and isinstance(identity, str) and identity
                and isinstance(value, (int, float)) and not isinstance(value, bool)):
            # sent by the widget even when it isn't in fallback mode
            bus = await asyncio.to_thread(find_player_bus, identity[:MAX_NAME])
            if bus:
                await asyncio.to_thread(change_volume, bus, identity[:MAX_NAME], float(value))
        else:
            await asyncio.to_thread(media_action, msg["action"], value, ws.media_player)
    elif msg.get("type") == "setApps":
        save_user_apps(msg.get("apps"))
    elif msg.get("type") == "setFollowPlayer" and isinstance(msg.get("value"), bool):
        save_user_audio("followPlayer", msg["value"])
    elif msg.get("type") == "exportPreset":
        reply = {"type": "presetFile", "op": "export"}
        try:
            reply["name"] = await asyncio.to_thread(write_preset_file, msg.get("path"), read_user())
        except PresetFileError as e:
            reply["error"] = e.code
        await ws.send(json.dumps(reply))
    elif msg.get("type") in ("setDesign", "setPreset", "resetDesign", "savePreset", "deletePreset",
                             "importPreset"):
        dropped = 0
        if msg["type"] == "importPreset":
            # only what was read from the file goes on, never fields of msg
            try:
                found = await asyncio.to_thread(read_preset_file, msg.get("path"))
            except PresetFileError as e:
                await ws.send(json.dumps({"type": "presetFile", "op": "import", "error": e.code}))
                return
            dropped = clean_design(found["design"])[1]
            fallback = os.path.splitext(os.path.basename(msg["path"]))[0]
            msg = {"type": "importPreset", "design": found["design"], "name": found["name"] or fallback}
        user = read_user()
        if edit["owner"] is ws:
            push_history(msg["type"], user)
        error = apply_design(msg, user)
        reply = edit_state(user)
        if error:
            if edit["owner"] is ws and edit["history"]:
                edit["history"].pop()  # nothing changed: no undo step
            reply["error"] = error
        await ws.send(json.dumps(reply))
        if msg["type"] == "importPreset":
            result = {"type": "presetFile", "op": "import"}
            if error:
                result["error"] = error
            else:
                result.update(name=msg["savedAs"], ignored=dropped)
            await ws.send(json.dumps(result))
    elif msg.get("type") == "beginEdit":
        begin_edit(ws)
        await ws.send(json.dumps(edit_state()))
    elif msg.get("type") == "commitEdit":
        commit_edit()
        if edit["owner"] is ws:
            await ws.send(json.dumps(edit_state()))
    elif msg.get("type") == "undo" and edit["owner"] is ws and edit["history"]:
        restore_design(edit["history"][-1])
        edit["history"].pop()  # only once it is back: a failed write keeps the step
        await ws.send(json.dumps(edit_state()))



async def ask_to_quit():
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(HOST, PORT), 2)
        key = base64.b64encode(os.urandom(16)).decode()
        writer.write((f"GET / HTTP/1.1\r\nHost: {HOST}:{PORT}\r\nUpgrade: websocket\r\n"
                      f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                      "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        await writer.drain()
        await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
        payload = json.dumps({"type": "quit"}).encode()
        mask = os.urandom(4)
        writer.write(struct.pack("!BB", 0x81, 0x80 | len(payload)) + mask
                     + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))
        await writer.drain()
        # stay connected until the old helper hangs up: it only reads our
        # message after sending its greeting (schema + config)
        try:
            await asyncio.wait_for(reader.read(), 3)
        except asyncio.TimeoutError:
            pass
        writer.close()
    except Exception as e:
        log("could not ask the running helper to quit:", e)


async def main():
    global stop_future
    if PORT_ENV and parse_port(PORT_ENV) is None:
        log(f"ignoring NPV_PORT={PORT_ENV[:16]!r}: not a port between {MIN_PORT} and {MAX_PORT}; using {DEFAULT_PORT}")
    await asyncio.to_thread(remove_legacy_sink)
    loop = asyncio.get_running_loop()
    stop = stop_future = loop.create_future()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda: stop.done() or stop.set_result(None))
    server = None
    for attempt in range(10):
        try:
            server = await asyncio.start_server(accept, HOST, PORT)
            break
        except OSError:
            owner = socket_uid((HOST, PORT), None, listening=True)
            if owner is not None and owner != os.getuid():
                # the widgets would be talking to someone else's server
                log(f"port {PORT} is held by another user (uid {owner}); "
                    "the widget can't reach this helper until it is freed")
            if not SERVICE:
                log("already running")
                return
            # the systemd service takes over from a helper the widget started
            if attempt == 0:
                await ask_to_quit()
            await asyncio.sleep(0.5)
    if server is None:
        log("port still busy, giving up")
        sys.exit(1)
    tasks = [asyncio.create_task(c) for c in (cava_loop(), config_watch_loop(), link_loop(), media_loop(), idle_loop(stop))]
    async with server:
        await stop
        # leaving this block waits for every connection handler (Python
        # 3.12+), and widgets never hang up by themselves: without this,
        # SIGTERM hangs until systemd kills us
        for ws in list(clients):
            ws.close()
    for t in tasks:
        t.cancel()
    if cava_proc and cava_proc.returncode is None:
        cava_proc.kill()


if __name__ == "__main__":
    asyncio.run(main())
