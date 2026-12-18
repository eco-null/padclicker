"""Settings model: profiles, mappings, validation, migration from v1, display names (Turkish UI)."""
import copy
import json
import os
import uuid
from pathlib import Path

from . import winapi

APP = "padclicker"
VERSION = "2.0.0"

# --- Inputs -------------------------------------------------------------------
# Controller buttons (SDL order) and pseudo buttons derived from analog input.
PAD_BUTTONS = ["a", "b", "x", "y", "back", "guide", "start", "leftstick", "rightstick",
               "leftshoulder", "rightshoulder", "dpup", "dpdown", "dpleft", "dpright",
               "misc1", "paddle1", "paddle2", "paddle3", "paddle4", "touchpad"]
PAD_PSEUDO = ["lt", "lt_full", "rt", "rt_full", "ls_up", "ls_down", "ls_left", "ls_right",
              "rs_up", "rs_down", "rs_left", "rs_right"]
PAD_NAMES = {
    "a": "A / Çarpı", "b": "B / Daire", "x": "X / Kare", "y": "Y / Üçgen",
    "back": "View / Share", "guide": "Xbox / PS tuşu", "start": "Menu / Options",
    "leftstick": "Sol çubuk basma (L3)", "rightstick": "Sağ çubuk basma (R3)",
    "leftshoulder": "LB / L1", "rightshoulder": "RB / R1",
    "dpup": "Yön tuşu yukarı", "dpdown": "Yön tuşu aşağı", "dpleft": "Yön tuşu sol", "dpright": "Yön tuşu sağ",
    "misc1": "Paylaş / Mikrofon", "paddle1": "Arka tuş 1", "paddle2": "Arka tuş 2",
    "paddle3": "Arka tuş 3", "paddle4": "Arka tuş 4", "touchpad": "Dokunmatik yüzey basma",
    "lt": "LT / L2 (yarım basış)", "lt_full": "LT / L2 (tam basış)",
    "rt": "RT / R2 (yarım basış)", "rt_full": "RT / R2 (tam basış)",
    "ls_up": "Sol çubuk yukarı", "ls_down": "Sol çubuk aşağı", "ls_left": "Sol çubuk sola",
    "ls_right": "Sol çubuk sağa", "rs_up": "Sağ çubuk yukarı", "rs_down": "Sağ çubuk aşağı",
    "rs_left": "Sağ çubuk sola", "rs_right": "Sağ çubuk sağa",
}
VPAD_CONTROLS = ["a", "b", "x", "y", "back", "guide", "start", "leftstick", "rightstick",
                 "leftshoulder", "rightshoulder", "dpup", "dpdown", "dpleft", "dpright", "touchpad",
                 "lt", "rt", "ls_up", "ls_down", "ls_left", "ls_right", "rs_up", "rs_down", "rs_left", "rs_right"]
VPAD_NAMES = dict(PAD_NAMES, lt="LT / L2", rt="RT / R2")

# The app's own hotkeys (cannot be mapped).
VK_ESC, VK_F8, VK_F9, VK_F10 = 0x1B, 0x77, 0x78, 0x79
RESERVED_VKS = {VK_F8, VK_F9, VK_F10}


def input_name(inp):
    kind, code = inp["kind"], inp["code"]
    if kind == "pad":
        return "Kumanda " + PAD_NAMES.get(code, str(code))
    if kind == "mouse":
        return winapi.MOUSE_NAMES.get(code, f"Fare {code}")
    if kind == "vpad":
        return "Kumanda " + VPAD_NAMES.get(code, str(code))
    return winapi.key_name(code)


def source_name(source):
    """Shortcut name; consecutive controller buttons share one "Kumanda" prefix (Kumanda LB / L1 + Y / Üçgen)."""
    if not source:
        return "—"
    parts, prev_pad = [], False
    for i in source:
        pad = i["kind"] == "pad"
        parts.append(PAD_NAMES.get(i["code"], str(i["code"])) if pad and prev_pad else input_name(i))
        prev_pad = pad
    return " + ".join(parts)


def input_key(inp):
    return (inp["kind"], inp["code"])


# --- Mapping options ------------------------------------------------------------
ACTIVATORS = {"press": "Basınca", "release": "Bırakınca", "double": "Çift basınca",
              "triple": "Üç kez basınca", "long": "Uzun basınca", "hold": "Basılı tutulduğu sürece",
              "toggle": "Her basışta aç / kapat"}
ACTIVATORS_SHORT = {"press": "Basınca", "release": "Bırakınca", "double": "Çift basınca",
                    "triple": "Üç basınca", "long": "Uzun basınca", "hold": "Basılıyken", "toggle": "Aç / kapat"}
HOLD_ACTIVATORS = ("hold", "toggle")  # turbo and holding only make sense for these
ACTION_TYPES = {"key": "Klavye tuşu", "mouse": "Fare tuşu veya tıklama", "macro": "Makro (tuş dizisi)",
                "vpad": "Kumanda tuşu (oyuna gönder)", "shift": "Katman değiştir (Shift)", "profile": "Profil değiştir",
                "launch": "Uygulama başlat", "radial": "Dairesel menü",
                "none": "Hiçbir şey yapma (tuşu devre dışı bırak)"}
SHIFT_MODES = {"hold": "Basılıyken etkin", "toggle": "Her basışta aç / kapat", "jump": "Kalıcı olarak geç"}
MOUSE_CODES = [winapi.MOUSE_LEFT, winapi.MOUSE_RIGHT, winapi.MOUSE_MIDDLE, winapi.MOUSE_X1,
               winapi.MOUSE_X2, winapi.WHEEL_UP, winapi.WHEEL_DOWN]
LAYERS = ["Ana katman"] + [f"Katman {i}" for i in range(1, 10)]

ANALOG_SOURCES = {"ls": "Sol çubuk", "rs": "Sağ çubuk", "lt": "Sol tetik (LT / L2)", "rt": "Sağ tetik (RT / R2)",
                  "gyro": "Jiroskop (gyro)", "touchpad": "Dokunmatik yüzey", "mouse": "Fare hareketi"}
ANALOG_TARGETS = {"mouse": "Fare imleci", "vpad_ls": "Sanal sol çubuk", "vpad_rs": "Sanal sağ çubuk",
                  "vpad_lt": "Sanal sol tetik", "vpad_rt": "Sanal sağ tetik",
                  "flick": "Flick Stick (hızlı dönüş)", "scroll": "Fare tekerleği"}
ANALOG_COMBOS = {"ls": ["mouse", "vpad_ls", "vpad_rs", "flick", "scroll"],
                 "rs": ["mouse", "vpad_rs", "vpad_ls", "flick", "scroll"],
                 "lt": ["vpad_lt", "vpad_rt"], "rt": ["vpad_rt", "vpad_lt"],
                 "gyro": ["mouse", "vpad_rs", "vpad_ls"], "touchpad": ["mouse"],
                 "mouse": ["vpad_rs", "vpad_ls"]}
VPAD_KINDS = {"none": "Otomatik", "x360": "Xbox 360", "ds4": "DualShock 4"}
THEMES = {"system": "Sistem ayarı", "dark": "Koyu", "light": "Açık"}
TRIGGER_EFFECTS = {"off": "Kapalı", "resist": "Sabit direnç", "vibrate": "Titreşimli direnç"}

DEFAULT_SETTINGS = {
    "autodetect": True, "default_profile": "Varsayılan", "active_profile": "Varsayılan",
    "overlay": True, "close_to_tray": True, "start_minimized": False, "always_admin": False,
    "restore_cursor": True, "tap_window_ms": 300, "long_press_ms": 500, "counts_per_360": 3000,
    "drivers_asked": False, "theme": "system",
    "crosshair": {"enabled": False, "shape": "cross", "size": 24, "thickness": 2, "gap": 4,
                  "color": "#10b981"},
}
CROSSHAIR_SHAPES = {"cross": "Artı", "dot": "Nokta", "circle": "Halka", "cross_dot": "Artı + nokta"}


def new_id():
    return uuid.uuid4().hex[:8]


def new_profile(name):
    return {"name": name, "apps": [], "title": "", "slot": 0, "vpad": "none", "hide_pad": False,
            "passthrough": True, "led": "", "trigger_effect": "off", "stick_deadzone": 0.3,
            "trigger_low": 0.15, "trigger_high": 0.9, "mappings": [], "analog": []}


def new_mapping(layer=0):
    return {"id": new_id(), "name": "", "layer": layer, "source": [], "activator": "press",
            "action": {"type": "key", "vk": None}, "turbo": 0.0, "block": False, "rumble": False}


def new_analog():
    return {"id": new_id(), "source": "rs", "target": "mouse", "sens": 1.0, "deadzone": 0.15,
            "curve": 1.5, "invert_y": False, "block": True, "while": None}


def default_config():
    return {"version": 2, "settings": copy.deepcopy(DEFAULT_SETTINGS),
            "profiles": [new_profile("Varsayılan")]}


# --- Validation -----------------------------------------------------------------
def _num(v, lo, hi, default):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return min(max(v, lo), hi)


def valid_input(i, kinds=("pad", "key", "mouse")):
    if not isinstance(i, dict) or i.get("kind") not in kinds:
        return None
    k, c = i["kind"], i.get("code")
    if k == "pad" and c in PAD_BUTTONS + PAD_PSEUDO:
        return {"kind": k, "code": c}
    if k == "key" and isinstance(c, int) and 0 < c < 0xFF and c not in RESERVED_VKS:
        return {"kind": k, "code": c}
    if k == "mouse" and c in MOUSE_CODES:
        return {"kind": k, "code": c}
    if k == "vpad" and c in VPAD_CONTROLS:
        return {"kind": k, "code": c}
    return None


def valid_action(a, depth=0):
    if not isinstance(a, dict):
        return None
    t = a.get("type")
    if t == "key":
        vk = a.get("vk")
        return {"type": t, "vk": vk} if isinstance(vk, int) and 0 < vk < 0xFF else None
    if t == "mouse":
        if a.get("button") not in MOUSE_CODES:
            return None
        x, y = a.get("x"), a.get("y")
        pos = isinstance(x, int) and isinstance(y, int)
        return {"type": t, "button": a["button"], "x": x if pos else None, "y": y if pos else None}
    if t == "macro":
        steps = []
        for s in a.get("steps") or []:
            op = s.get("op") if isinstance(s, dict) else None
            if op in ("tap", "down", "up"):
                inp = valid_input(s.get("input"), ("key", "mouse", "vpad"))
                if inp:
                    steps.append({"op": op, "input": inp})
            elif op == "wait":
                steps.append({"op": op, "ms": int(_num(s.get("ms"), 1, 600000, 50))})
            elif op == "move" and isinstance(s.get("x"), int) and isinstance(s.get("y"), int):
                steps.append({"op": op, "x": s["x"], "y": s["y"]})
        return {"type": t, "steps": steps} if steps else None
    if t == "vpad":
        return {"type": t, "control": a["control"]} if a.get("control") in VPAD_CONTROLS else None
    if t == "shift":
        if a.get("mode") not in SHIFT_MODES:
            return None
        return {"type": t, "layer": int(_num(a.get("layer"), 0, 9, 1)), "mode": a["mode"]}
    if t == "profile":
        return {"type": t, "name": str(a["name"])} if a.get("name") else None
    if t == "launch":
        return {"type": t, "path": str(a["path"]), "args": str(a.get("args") or "")} if a.get("path") else None
    if t == "radial":
        if depth:
            return None
        items = []
        for it in a.get("items") or []:
            act = valid_action(it.get("action"), depth + 1) if isinstance(it, dict) else None
            if act and act["type"] not in ("radial",):
                items.append({"label": str(it.get("label") or "Seçenek")[:40], "action": act})
        return {"type": t, "items": items[:8]} if items else None
    if t == "none":
        return {"type": t}
    return None


def valid_mapping(m):
    if not isinstance(m, dict):
        return None
    source = [valid_input(i) for i in (m.get("source") or [])]
    if not source or None in source or len(source) > 4:
        return None
    action = valid_action(m.get("action"))
    act = m.get("activator")
    if not action or act not in ACTIVATORS:
        return None
    if action["type"] == "radial" or (action["type"] == "shift" and action["mode"] == "hold"):
        act = "hold"
    return {"id": str(m.get("id") or new_id()), "name": str(m.get("name") or "")[:60],
            "layer": int(_num(m.get("layer"), 0, 9, 0)), "source": source, "activator": act,
            "action": action, "turbo": round(_num(m.get("turbo"), 0, 3600, 0), 3) if m.get("turbo") else 0.0,
            "block": bool(m.get("block")), "rumble": bool(m.get("rumble"))}


def valid_analog(a):
    if not isinstance(a, dict) or a.get("source") not in ANALOG_COMBOS:
        return None
    if a.get("target") not in ANALOG_COMBOS[a["source"]]:
        return None
    w = valid_input(a.get("while")) if a.get("while") else None
    return {"id": str(a.get("id") or new_id()), "source": a["source"], "target": a["target"],
            "sens": _num(a.get("sens"), 0.05, 20, 1.0), "deadzone": _num(a.get("deadzone"), 0, 0.9, 0.15),
            "curve": _num(a.get("curve"), 0.5, 4, 1.5), "invert_y": bool(a.get("invert_y")),
            "block": bool(a.get("block", True)), "while": w}


def _color(v):
    return v if isinstance(v, str) and len(v) == 7 and v.startswith("#") else ""


def valid_profile(p):
    if not isinstance(p, dict) or not str(p.get("name") or "").strip():
        return None
    out = new_profile(str(p["name"]).strip()[:40])
    out["apps"] = [str(a).lower() for a in (p.get("apps") or []) if str(a).strip()][:10]
    out["title"] = str(p.get("title") or "")[:80]
    out["slot"] = int(_num(p.get("slot"), 0, 4, 0))
    out["vpad"] = p.get("vpad") if p.get("vpad") in VPAD_KINDS else "none"
    out["hide_pad"] = bool(p.get("hide_pad"))
    out["passthrough"] = bool(p.get("passthrough", True))
    out["led"] = _color(p.get("led"))
    out["trigger_effect"] = p.get("trigger_effect") if p.get("trigger_effect") in TRIGGER_EFFECTS else "off"
    out["stick_deadzone"] = _num(p.get("stick_deadzone"), 0.05, 0.95, 0.3)
    out["trigger_low"] = _num(p.get("trigger_low"), 0.02, 0.95, 0.15)
    out["trigger_high"] = _num(p.get("trigger_high"), out["trigger_low"], 1.0, 0.9)
    out["mappings"] = [m for m in map(valid_mapping, p.get("mappings") or []) if m]
    out["analog"] = [a for a in map(valid_analog, p.get("analog") or []) if a]
    return out


def _action_uses_vpad(a):
    if a["type"] == "vpad":
        return True
    if a["type"] == "macro":
        return any((s.get("input") or {}).get("kind") == "vpad" for s in a["steps"])
    if a["type"] == "radial":
        return any(_action_uses_vpad(it["action"]) for it in a["items"])
    return False


def uses_vpad(profile):
    """True when a mapping or analog mapping of the profile sends virtual controller input."""
    return (any(_action_uses_vpad(m["action"]) for m in profile["mappings"])
            or any(a["target"].startswith("vpad") for a in profile["analog"]))


def valid_settings(s):
    out = copy.deepcopy(DEFAULT_SETTINGS)
    if not isinstance(s, dict):
        return out
    for k, d in DEFAULT_SETTINGS.items():
        v = s.get(k)
        if k == "crosshair" and isinstance(v, dict):
            c = out["crosshair"]
            c["enabled"] = bool(v.get("enabled"))
            c["shape"] = v.get("shape") if v.get("shape") in CROSSHAIR_SHAPES else "cross"
            c["size"] = int(_num(v.get("size"), 6, 200, 24))
            c["thickness"] = int(_num(v.get("thickness"), 1, 10, 2))
            c["gap"] = int(_num(v.get("gap"), 0, 50, 4))
            c["color"] = _color(v.get("color")) or "#10b981"
        elif isinstance(d, bool) and isinstance(v, bool):
            out[k] = v
        elif isinstance(d, int) and not isinstance(d, bool) and isinstance(v, (int, float)):
            out[k] = int(_num(v, 50 if k.endswith("_ms") else 100, 100000, d))
        elif k == "theme":
            out[k] = v if v in THEMES else "system"
        elif isinstance(d, str) and isinstance(v, str):
            out[k] = v
    return out


def validate(data):
    """Returns a valid configuration, dropping broken entries."""
    if isinstance(data, dict) and data.get("version") == 1:
        data = migrate_v1(data)
    if not isinstance(data, dict):
        return default_config()
    profiles, names = [], set()
    for p in data.get("profiles") or []:
        p = valid_profile(p)
        if p and p["name"].lower() not in names:
            names.add(p["name"].lower())
            profiles.append(p)
    if not profiles:
        profiles = [new_profile("Varsayılan")]
    s = valid_settings(data.get("settings"))
    pn = [p["name"] for p in profiles]
    if s["default_profile"] not in pn:
        s["default_profile"] = pn[0]
    if s["active_profile"] not in pn:
        s["active_profile"] = s["default_profile"]
    return {"version": 2, "settings": s, "profiles": profiles}


# --- Migration from v1 (single-list autoclicker) -----------------------------------
_V1_PAD = {0x1000: "a", 0x2000: "b", 0x4000: "x", 0x8000: "y", 0x0100: "leftshoulder",
           0x0200: "rightshoulder", 0x10000: "lt", 0x20000: "rt", 0x0001: "dpup", 0x0002: "dpdown",
           0x0004: "dpleft", 0x0008: "dpright", 0x0010: "start", 0x0020: "back",
           0x0040: "leftstick", 0x0080: "rightstick"}
_V1_CLICK = {"left": winapi.MOUSE_LEFT, "right": winapi.MOUSE_RIGHT, "middle": winapi.MOUSE_MIDDLE}


def migrate_v1(d):
    p = new_profile("Varsayılan")
    s = d.get("settings") or {}
    if s.get("window_only") and s.get("window_title"):
        p["title"] = str(s["window_title"])
    for t in d.get("targets") or []:
        try:
            trig, act = t["trigger"], t["action"]
            if trig["kind"] == "pad":
                src = {"kind": "pad", "code": _V1_PAD[trig["code"]]}
            else:
                src = {"kind": trig["kind"], "code": trig["code"]}
            if act["kind"] == "key":
                action = {"type": "key", "vk": act["vk"]}
            else:
                action = {"type": "mouse", "button": _V1_CLICK[act["button"]], "x": act["x"], "y": act["y"]}
            p["mappings"].append({"id": new_id(), "name": t.get("name", ""), "layer": 0, "source": [src],
                                  "activator": "toggle" if t.get("mode") == "toggle" else "hold",
                                  "action": action, "turbo": float(t["interval"]), "block": False,
                                  "rumble": False})
        except (KeyError, TypeError, ValueError):
            continue
    cfg = default_config()
    cfg["profiles"] = [p]
    cfg["settings"]["restore_cursor"] = bool(s.get("restore_cursor", True))
    return cfg


# --- Display names --------------------------------------------------------------
def action_name(a):
    t = a["type"]
    if t == "key":
        return f"{winapi.key_name(a['vk'])} tuşu" if a.get("vk") else "—"
    if t == "mouse":
        n = winapi.MOUSE_NAMES[a["button"]]
        return f"{n} · {a['x']}, {a['y']}" if a.get("x") is not None else n
    if t == "macro":
        return f"Makro · {len(a['steps'])} adım"
    if t == "vpad":
        return "Kumanda tuşu: " + VPAD_NAMES[a["control"]]
    if t == "shift":
        if a["mode"] == "jump":
            return f"{LAYERS[a['layer']]} katmanına geç"
        return f"{LAYERS[a['layer']]} · {SHIFT_MODES[a['mode']].lower()}"
    if t == "profile":
        return f"Profile geç: {a['name']}"
    if t == "launch":
        return "Başlat: " + os.path.basename(a["path"])
    if t == "radial":
        return f"Dairesel menü · {len(a['items'])} seçenek"
    return "Devre dışı"


STEP_OPS = {"tap": "Bas ve bırak", "down": "Basılı tut", "up": "Bırak"}


def step_name(s):
    if s["op"] == "wait":
        return f"Bekle: {s['ms']} ms"
    if s["op"] == "move":
        return f"İmleci taşı: {s['x']}, {s['y']}"
    return f"{STEP_OPS[s['op']]}: {input_name(s['input'])}"


# --- Files ----------------------------------------------------------------------
def config_path():
    return Path(os.environ.get("APPDATA") or Path.home()) / APP / "config.json"


def load(path=None):
    path = path or config_path()
    try:
        return validate(json.loads(path.read_text(encoding="utf-8"))), None
    except FileNotFoundError:
        return default_config(), None
    except (OSError, ValueError) as e:
        return default_config(), f"Ayar dosyası okunamadı, varsayılanla başlıyor: {e}"


def save(cfg, path=None):
    path = path or config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def export_profile(profile, path):
    Path(path).write_text(json.dumps({"padclicker_profile": 2, "profile": profile}, ensure_ascii=False,
                                     indent=2), encoding="utf-8")


def import_profile(path, existing_names):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    p = valid_profile(data.get("profile") if isinstance(data, dict) and "profile" in data else data)
    if not p:
        raise ValueError("Bu dosyada geçerli bir padclicker profili yok.")
    base, n = p["name"], 2
    while p["name"].lower() in {x.lower() for x in existing_names}:
        p["name"] = f"{base} ({n})"
        n += 1
    return p
