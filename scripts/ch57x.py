#!/usr/bin/env python3
"""
ch57x-macro-pad — self-contained configurator for CH57x "MINI KeyBoard" macro pads.

Devices : SIKAI CASE "MINI KeyBoard", ESERGY FORT, BRIMFORD and other CH57x-based
          USB macro pads sold on Amazon / AliExpress.
USB IDs : 1189:8840, 1189:8842, 1189:8850, 514c:8851  -> "884x" protocol
          1189:8890                                  -> "8890" protocol
          514c:8850                                  -> unsupported (different protocol)

Writes key bindings, macros, media keys, mouse actions and (884x) LED modes into
the pad's onboard memory, so they work on any OS afterwards with no software.

No third-party dependencies. The configuration channel is the HID interface with
a vendor-defined usage page (0xFF00); it is driven through /dev/hidraw directly.

Protocol reimplemented from:
  * kriomant/ch57x-keyboard-tool                        (MIT)
  * renanborgez/sikai-macos-mini-keyboard-configurator   (MIT)
`selftest` runs both projects' published byte vectors.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time

REPORT_ID = 0x03
REPORT_SIZE = 64
NUM_LAYERS = 3
MSG_GAP = 0.004  # seconds between reports

# --------------------------------------------------------------------------
# devices / layouts
# --------------------------------------------------------------------------

# (vendor, product, protocol, preferred interrupt OUT endpoint)
DEVICES = [
    (0x1189, 0x8840, "884x", 0x04),
    (0x1189, 0x8842, "884x", 0x04),
    (0x1189, 0x8850, "884x", 0x04),
    (0x514C, 0x8851, "884x", 0x02),
    (0x1189, 0x8890, "8890", 0x02),
    # The endpoint is per device, not per protocol: 514c:8851 uses 0x02 while
    # the other 884x ids use 0x04.
    #
    # The reference tool classifies 514c:8850 as its third model (ch57x-3, 0xFD
    # framing). The unit tested here accepted the 884x (0xFE) framing on EP 0x04
    # and was verified key by key; other units with this id may be ch57x-3.
    (0x514C, 0x8850, "884x", 0x04),
]
FAMILY_VENDORS = (0x1189, 0x514C)

# (id, description, rows, cols, knobs)
LAYOUTS = [
    ("15-3", "15 keys / 3 knobs", 3, 5, 3),
    ("12-4", "12 keys / 4 knobs", 3, 4, 4),
    ("12-3", "12 keys / 3 knobs", 3, 4, 3),
    ("12-2", "12 keys / 2 knobs", 3, 4, 2),
    ("9-2", "9 keys / 2 knobs", 3, 3, 2),
    ("6-1", "6 keys / 1 knob", 2, 3, 1),
    ("4-0", "4 keys / no knob", 1, 4, 0),
    ("3-1", "3 keys / 1 knob", 1, 3, 1),
    ("3-0", "3 keys / no knob", 1, 3, 0),
]
LAYOUT_BY_ID = {l[0]: l for l in LAYOUTS}

CAPS = {
    "884x": dict(max_steps=18, delay=True, led=True, max_keys=15, max_knobs=4),
    "8890": dict(max_steps=5, delay=False, led=False, max_keys=12, max_knobs=3),
}


def device_info(vendor, product):
    """(protocol, preferred_endpoint), or (None, None) if unsupported."""
    for vid, pid, protocol, endpoint in DEVICES:
        if vid == vendor and pid == product:
            return protocol, endpoint
    return None, None


def protocol_for(vendor, product):
    return device_info(vendor, product)[0]


def layout_supported(layout_id, protocol):
    _, _, rows, cols, knobs = LAYOUT_BY_ID[layout_id]
    caps = CAPS[protocol]
    if rows * cols > caps["max_keys"] or knobs > caps["max_knobs"]:
        return False
    # 884x: a 4th knob reuses the ids of keys 13-15, so 4 knobs means <= 12 keys.
    if protocol == "884x" and knobs == 4 and rows * cols > 12:
        return False
    return True


def is_limited(layout_id):
    """Single-row models with at most 3 keys only accept modifiers on the first
    step of a sequence."""
    _, _, rows, cols, _knobs = LAYOUT_BY_ID[layout_id]
    return (rows == 1 or cols == 1) and rows * cols <= 3


# --------------------------------------------------------------------------
# key / modifier / media tables
# --------------------------------------------------------------------------

KEYS = {}
for _i, _c in enumerate("abcdefghijklmnopqrstuvwxyz"):
    KEYS[_c] = 0x04 + _i
for _i, _c in enumerate("1234567890"):
    KEYS[_c] = 0x1E + _i
for _i in range(1, 13):
    KEYS["f%d" % _i] = 0x3A + _i - 1
for _i in range(13, 25):
    KEYS["f%d" % _i] = 0x68 + _i - 13
for _i, _c in enumerate("1234567890"):
    KEYS["numpad%s" % _c] = 0x59 + _i
KEYS.update({
    "enter": 0x28, "escape": 0x29, "esc": 0x29, "backspace": 0x2A, "tab": 0x2B,
    "space": 0x2C, "minus": 0x2D, "equal": 0x2E, "leftbracket": 0x2F,
    "rightbracket": 0x30, "backslash": 0x31, "nonushash": 0x32,
    "semicolon": 0x33, "quote": 0x34, "grave": 0x35, "comma": 0x36, "dot": 0x37,
    "slash": 0x38, "capslock": 0x39, "caps": 0x39, "printscreen": 0x46,
    "scrolllock": 0x47, "pause": 0x48, "insert": 0x49, "ins": 0x49,
    "home": 0x4A, "pageup": 0x4B, "pgup": 0x4B, "delete": 0x4C, "del": 0x4C,
    "end": 0x4D, "pagedown": 0x4E, "pgdn": 0x4E, "right": 0x4F, "left": 0x50,
    "down": 0x51, "up": 0x52, "numlock": 0x53, "numpadslash": 0x54,
    "numpadasterisk": 0x55, "numpadminus": 0x56, "numpadplus": 0x57,
    "numpadenter": 0x58, "numpaddot": 0x63, "nonusbackslash": 0x64,
    "application": 0x65, "power": 0x66, "numpadequal": 0x67,
})

MODIFIERS = {
    "ctrl": 0x01, "shift": 0x02, "alt": 0x04, "opt": 0x04, "win": 0x08, "cmd": 0x08,
    "rctrl": 0x10, "rshift": 0x20, "ralt": 0x40, "ropt": 0x40, "rwin": 0x80,
    "rcmd": 0x80,
}

MEDIA = {
    "screenbrightnessup": 0x6F, "brightnessup": 0x6F,
    "screenbrightnessdown": 0x70, "brightnessdown": 0x70,
    "next": 0xB5, "previous": 0xB6, "prev": 0xB6, "stop": 0xB7, "play": 0xCD,
    "mute": 0xE2, "volumeup": 0xE9, "volumedown": 0xEA, "favorites": 0x182,
    "calculator": 0x192, "screenlock": 0x19E, "webpagehome": 0x223,
    "webpageback": 0x224, "webpageforward": 0x225,
}

MOUSE_MODS = {"ctrl": 0x01, "shift": 0x02, "alt": 0x04}
MOUSE_BUTTONS = {"left": 0x01, "right": 0x02, "middle": 0x04}
MOUSE_CLICK_ALIAS = {"click": 0x01, "lclick": 0x01, "rclick": 0x02, "mclick": 0x04}

LED_COLORS = ["white", "red", "orange", "yellow", "green", "cyan", "blue", "purple"]


# --------------------------------------------------------------------------
# action parser  (same grammar as ch57x-keyboard-tool)
# --------------------------------------------------------------------------

class ParseError(Exception):
    pass


_MOD_PREFIX = re.compile(
    r"^((?:%s)-)+" % "|".join(sorted(MODIFIERS, key=len, reverse=True)), re.I)
_MOD_NAME = re.compile(r"^[A-Za-z]+$")
_ALPHA_NUM = re.compile(r"^[A-Za-z0-9]+$")


def _parse_code(token):
    m = re.fullmatch(r"<(\d+)>", token)
    if m:
        return int(m.group(1))
    if _ALPHA_NUM.fullmatch(token):
        key = KEYS.get(token.lower())
        if key is not None:
            return key
    raise ParseError("unknown key %r" % token)


def parse_accord(text):
    """One chord: optional 'mod-' prefix, then a key code or a lone modifier."""
    mods = 0
    m = _MOD_PREFIX.match(text)
    if m:
        for name in re.findall(r"([A-Za-z]+)-", m.group(0), re.I):
            mods |= MODIFIERS[name.lower()]
        text = text[m.end():]
    if not text:
        raise ParseError("expected a key")
    if _MOD_NAME.fullmatch(text) and text.lower() in MODIFIERS:
        return {"mods": mods | MODIFIERS[text.lower()], "code": None}
    return {"mods": mods, "code": _parse_code(text)}


def _parse_buttons(text):
    buttons = 0
    for part in text.split("+"):
        part = part.strip().lower()
        if part not in MOUSE_BUTTONS:
            raise ParseError("unknown mouse button %r" % part)
        buttons |= MOUSE_BUTTONS[part]
    if not buttons:
        raise ParseError("no mouse button given")
    return buttons


def _parse_mouse(text):
    mods = 0
    m = re.match(r"^(ctrl|shift|alt)-", text, re.I)
    if m:
        mods = MOUSE_MODS[m.group(1).lower()]
        text = text[m.end():]

    m = re.match(r"^click\(([^)]*)\)", text, re.I)
    if m and _full(text, m):
        return ("click", {"buttons": _parse_buttons(m.group(1)), "mods": mods})

    m = re.match(r"^((?:lclick|rclick|mclick|click)(?:\+(?:lclick|rclick|mclick|click))*)",
                 text, re.I)
    if m and _full(text, m):
        buttons = 0
        for tok in re.split(r"\+", m.group(1), flags=re.I):
            buttons |= MOUSE_CLICK_ALIAS[tok.lower()]
        return ("click", {"buttons": buttons, "mods": mods})

    m = re.match(r"^wheel\((-?\d+)\)", text, re.I)
    if m and _full(text, m):
        return ("wheel", {"delta": _delta(m.group(1)), "mods": mods})
    if re.fullmatch(r"wheelup", text, re.I):
        return ("wheel", {"delta": 1, "mods": mods})
    if re.fullmatch(r"wheeldown", text, re.I):
        return ("wheel", {"delta": -1, "mods": mods})

    m = re.match(r"^move\((-?\d+),(-?\d+)\)", text, re.I)
    if m and _full(text, m):
        return ("move", {"dx": _delta(m.group(1)), "dy": _delta(m.group(2)), "mods": mods})

    m = re.match(r"^drag\(([^)]*),(-?\d+),(-?\d+)\)", text, re.I)
    if m and _full(text, m):
        return ("drag", {"buttons": _parse_buttons(m.group(1)),
                         "dx": _delta(m.group(2)), "dy": _delta(m.group(3)),
                         "mods": mods})
    raise ParseError("not a mouse action")


def _full(text, match):
    return match.end() == len(text)


def _delta(token):
    value = int(token)
    if not -128 <= value <= 127:
        raise ParseError("value out of range -128..127: %d" % value)
    return value


def parse_media(text):
    code = MEDIA.get(text.lower())
    if code is None:
        raise ParseError("not a media key")
    return ("media", code)


def parse_keyboard(text):
    delay = 0
    m = re.match(r"^\{([^}]*)\}", text)
    if m:
        for part in m.group(1).split(","):
            part = part.strip()
            mm = re.fullmatch(r"delay\((\d+)\)", part)
            if not mm:
                raise ParseError("bad macro option %r" % part)
            delay = int(mm.group(1))
        text = text[m.end():]
    if not text:
        raise ParseError("empty keyboard action")
    steps = [parse_accord(part.strip()) for part in text.split(",")]
    return ("keys", {"steps": steps, "delay": delay})


def parse_action(text):
    text = (text or "").strip()
    if not text:
        raise ParseError("empty action")
    for fn in (_parse_mouse, parse_media, parse_keyboard):
        try:
            return fn(text)
        except ParseError:
            continue
    raise ParseError("cannot parse action: %r" % text)


# --------------------------------------------------------------------------
# encoders
# --------------------------------------------------------------------------

def msg(data):
    """Pad a message to the 64-byte report payload."""
    data = bytes(data)[:REPORT_SIZE]
    return data + b"\x00" * (REPORT_SIZE - len(data))


def _kind(action):
    return {"keys": 1, "media": 2, "click": 3, "wheel": 3, "move": 3, "drag": 3}[action[0]]


def target_id(protocol, layout_id, kind, index, part=None):
    _, _, rows, cols, knobs = LAYOUT_BY_ID[layout_id]
    if kind == "key":
        if not 0 <= index < rows * cols:
            raise ValueError("Key %d does not exist on this model" % (index + 1))
        return index + 1
    if not 0 <= index < knobs:
        raise ValueError("Knob %d does not exist on this model" % (index + 1))
    p = {"ccw": 0, "press": 1, "cw": 2}[part]
    if protocol == "8890":
        return 13 + 3 * index + p
    # 884x: knobs 1-3 use 16+; on 12-key / 4-knob boards the 4th knob takes the
    # ids of keys 13-15.
    if index == 3:
        return 13 + p
    return 16 + 3 * index + p


def encode_binding_884x(layer, tid, action):
    level = layer + 1
    head = [REPORT_ID, 0xFE, tid, level, _kind(action), 0, 0, 0, 0, 0]
    out = []
    kind, payload = action
    if kind == "keys":
        steps = payload["steps"]
        count = 0 if (len(steps) == 1 and steps[0]["code"] is None) else len(steps)
        body = list(head) + [count]
        for step in steps:
            body.append(step["mods"])
            body.append(step["code"] or 0)
        out.append(msg(body))
        delay = payload["delay"]
        if delay:
            out.append(msg([REPORT_ID, 0xFE, tid, level, 0x05,
                            delay & 0xFF, (delay >> 8) & 0xFF]))
    elif kind == "media":
        code = payload
        out.append(msg(list(head) + [0, code & 0xFF, (code >> 8) & 0xFF]))
    elif kind == "click":
        out.append(msg(list(head) + [0x01, payload["mods"], payload["buttons"]]))
    elif kind == "wheel":
        out.append(msg(list(head) + [0x03, payload["mods"], 0, 0, 0,
                                     payload["delta"] & 0xFF]))
    elif kind == "move":
        out.append(msg(list(head) + [0x05, payload["mods"], 0,
                                     payload["dx"] & 0xFF, payload["dy"] & 0xFF]))
    elif kind == "drag":
        out.append(msg(list(head) + [0x05, payload["mods"], payload["buttons"],
                                     payload["dx"] & 0xFF, payload["dy"] & 0xFF]))
    out += [msg([REPORT_ID, 0xAA, 0xAA]),
            msg([REPORT_ID, 0xFD, 0xFE, 0xFF]),
            msg([REPORT_ID, 0xAA, 0xAA])]
    return out


def encode_binding_8890(layer, tid, action):
    level = layer + 1
    tag = (level << 4) | _kind(action)
    out = [msg([REPORT_ID, 0xFE, level, 0x01, 0x01])]
    kind, payload = action
    if kind == "keys":
        steps = payload["steps"]
        chords = [{"mods": 0, "code": None}] + steps
        for i, step in enumerate(chords):
            out.append(msg([REPORT_ID, tid, tag, len(steps), i,
                            step["mods"], step["code"] or 0]))
    elif kind == "media":
        out.append(msg([REPORT_ID, tid, tag, payload & 0xFF, (payload >> 8) & 0xFF]))
    elif kind == "click":
        out.append(msg([REPORT_ID, tid, tag, payload["buttons"], 0, 0, 0,
                        payload["mods"]]))
    elif kind == "wheel":
        out.append(msg([REPORT_ID, tid, tag, 0, 0, 0, payload["delta"] & 0xFF,
                        payload["mods"]]))
    elif kind == "move":
        out.append(msg([REPORT_ID, tid, tag, 0, payload["dx"] & 0xFF,
                        payload["dy"] & 0xFF, 0, payload["mods"]]))
    elif kind == "drag":
        out.append(msg([REPORT_ID, tid, tag, payload["buttons"],
                        payload["dx"] & 0xFF, payload["dy"] & 0xFF, 0,
                        payload["mods"]]))
    out.append(msg([REPORT_ID, 0xAA, 0xAA]))
    return out


def led_code(mode, color):
    ci = max(0, LED_COLORS.index(color)) if color in LED_COLORS else 0
    if mode == "off":
        return 0x00
    if mode == "backlight":
        return 0x05 if ci == 0 else (ci << 4) | 1
    if mode == "shock":
        return (max(ci, 1) << 4) | 2
    if mode == "shock2":
        return (max(ci, 1) << 4) | 3
    if mode == "press":
        return (max(ci, 1) << 4) | 4
    raise ParseError("unknown LED mode %r" % mode)


def encode_led_884x(layer, mode, color):
    return [msg([REPORT_ID, 0xFE, 0xB0, layer + 1, 0x08, 0, 0, 0, 0, 0, 0x01,
                 0x00, led_code(mode, color)]),
            msg([REPORT_ID, 0xFD, 0xFE, 0xFF])]


def encode_led_8890(mode_number):
    return [msg([REPORT_ID, 0xA1, 0x01]),
            msg([REPORT_ID, 0xB0, 0x18, mode_number]),
            msg([REPORT_ID, 0xAA, 0xA1])]


def encode_select_layer(layer):
    """ch57x-2 (1189:8890) only: select the live layer from the host.

    Documented by visiuun/VMacropad and confirmed against k8890.rs; the 884x
    family ignores it (the layer is a physical switch there)."""
    if not 1 <= layer <= NUM_LAYERS:
        raise ValueError("layer must be 1..%d" % NUM_LAYERS)
    return [msg([REPORT_ID, 0xA1, layer])]


def encode_binding(protocol, layout_id, layer, target, action):
    if not 0 <= layer < NUM_LAYERS:
        raise ValueError("invalid layer %d" % layer)
    kind, index, part = target
    tid = target_id(protocol, layout_id, kind, index, part)
    label = ("Key %d" % (index + 1)) if kind == "key" else \
            ("Knob %d %s" % (index + 1, part))
    try:
        _check_action(protocol, layout_id, action)
    except ValueError as exc:
        raise ValueError("Layer %d, %s: %s" % (layer + 1, label, exc))
    if protocol == "8890":
        return encode_binding_8890(layer, tid, action)
    return encode_binding_884x(layer, tid, action)


def _check_action(protocol, layout_id, action):
    caps = CAPS[protocol]
    kind, payload = action
    if kind == "keys":
        if len(payload["steps"]) > caps["max_steps"]:
            raise ValueError("at most %d keys per sequence on this keyboard"
                             % caps["max_steps"])
        if payload["delay"] and not caps["delay"]:
            raise ValueError("this chip does not support delays")
        if payload["delay"] > 6000:
            raise ValueError("maximum delay is 6000 ms")
        if is_limited(layout_id) and any(s["mods"] for s in payload["steps"][1:]):
            raise ValueError("this model only supports modifiers on the first key "
                             "of a sequence")
    elif kind == "click" and not payload["buttons"]:
        raise ValueError("mouse click needs at least one button")


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------

def load_config(path):
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read()
    try:
        import yaml  # type: ignore
        return yaml.safe_load(text)
    except ImportError:
        return json.loads(text)


def render_config(config):
    """Validate and flatten a config into per-layer (buttons, knobs) action lists."""
    layout_id = config.get("layout")
    rows = config.get("rows")
    cols = config.get("columns")
    knobs = config.get("knobs")
    if layout_id:
        _, _, lrows, lcols, lknobs = LAYOUT_BY_ID[layout_id]
        rows = lrows if rows is None else rows
        cols = lcols if cols is None else cols
        knobs = lknobs if knobs is None else knobs
    if rows is None or cols is None or knobs is None:
        raise ValueError("set 'layout' or all of rows/columns/knobs")
    layout_id = layout_id or _guess_layout(rows, cols, knobs)
    orientation = (config.get("orientation") or "normal").lower()
    if orientation not in ("normal", "upsidedown", "clockwise", "counterclockwise"):
        raise ValueError("bad orientation %r" % orientation)

    layers = []
    for i, layer in enumerate(config.get("layers") or []):
        (orows, ocols) = (rows, cols) if orientation in ("normal", "upsidedown") \
            else (cols, rows)
        grid = layer.get("buttons") or []
        if len(grid) != orows or any(len(r) != ocols for r in grid):
            raise ValueError("layer %d: buttons grid must be %d x %d"
                             % (i + 1, orows, ocols))
        knob_list = layer.get("knobs") or []
        if len(knob_list) != knobs:
            raise ValueError("layer %d: expected %d knob(s)" % (i + 1, knobs))
        buttons = _reorient_grid(orientation, rows, cols, grid)
        knobs_out = _reorient_row(orientation, knob_list)
        layers.append({"led": layer.get("led"), "buttons": buttons, "knobs": knobs_out})
    return {"layout": layout_id, "rows": rows, "columns": cols, "knobs": knobs,
            "orientation": orientation, "layers": layers}


def _guess_layout(rows, cols, knobs):
    for lid, _, r, c, k in LAYOUTS:
        if (r, c, k) == (rows, cols, knobs):
            return lid
    return "15-3"


def _reorient_grid(orientation, rows, cols, data):
    out = []
    for i in range(rows * cols):
        r, c = divmod(i, cols)
        if orientation == "normal":
            pr, pc = r, c
        elif orientation == "upsidedown":
            pr, pc = rows - r - 1, cols - c - 1
        elif orientation == "clockwise":
            pr, pc = c, rows - r - 1
        else:  # counterclockwise
            pr, pc = cols - c - 1, r
        out.append(data[pr][pc])
    return out


def _reorient_row(orientation, data):
    if orientation in ("upsidedown", "clockwise"):
        return list(reversed(data))
    return list(data)


def encode_profile(config, protocol):
    rendered = render_config(config)
    layout_id = rendered["layout"]
    if not layout_supported(layout_id, protocol):
        raise ValueError('the "%s" model is not supported by this keyboard chip'
                         % layout_id)
    layers = rendered["layers"]
    order = list(range(len(layers)))
    active = config.get("active_layer")
    if active is not None:
        if not 1 <= active <= len(order):
            raise ValueError("active_layer must be 1..%d" % len(order))
        # The pad makes the last-written layer the live one, so write the chosen
        # layer last.
        order.remove(active - 1)
        order.append(active - 1)
    out = []
    for layer_idx in order:
        layer = layers[layer_idx]
        for i, action in enumerate(layer["buttons"]):
            if action is None:
                continue
            out += encode_binding(protocol, layout_id, layer_idx,
                                  ("key", i, None), parse_action(action))
        for k, knob in enumerate(layer["knobs"]):
            for part in ("ccw", "press", "cw"):
                action = knob.get(part)
                if action is None:
                    continue
                out += encode_binding(protocol, layout_id, layer_idx,
                                      ("knob", k, part), parse_action(action))
        if CAPS[protocol]["led"] and layer.get("led"):
            led = layer["led"]
            out += encode_led_884x(layer_idx, led.get("mode", "off"),
                                   led.get("color", "red"))
    return out, rendered


# --------------------------------------------------------------------------
# USB transport — libusb-1.0 through ctypes (stdlib only)
# --------------------------------------------------------------------------
#
# The configuration channel is not a normal hidraw interface. On the 8890 it is
# a bare interrupt OUT endpoint (0x02) on interface 1 that has *no* hidraw node
# at all, so /dev/hidraw cannot reach it. The reference tool drives it with
# libusb; we do the same via ctypes, so the only requirement is the system
# libusb-1.0 (present wherever `lsusb` is).

import ctypes
import ctypes.util


class _Endpoint(ctypes.Structure):
    _fields_ = [
        ("bLength", ctypes.c_uint8), ("bDescriptorType", ctypes.c_uint8),
        ("bEndpointAddress", ctypes.c_uint8), ("bmAttributes", ctypes.c_uint8),
        ("wMaxPacketSize", ctypes.c_uint16), ("bInterval", ctypes.c_uint8),
        ("bRefresh", ctypes.c_uint8), ("bSynchAddress", ctypes.c_uint8),
        ("extra", ctypes.c_void_p), ("extra_length", ctypes.c_int),
    ]


class _InterfaceDescriptor(ctypes.Structure):
    pass


class _Interface(ctypes.Structure):
    _fields_ = [("altsetting", ctypes.POINTER(_InterfaceDescriptor)),
                ("num_altsettings", ctypes.c_int)]


_InterfaceDescriptor._fields_ = [
    ("bLength", ctypes.c_uint8), ("bDescriptorType", ctypes.c_uint8),
    ("bInterfaceNumber", ctypes.c_uint8), ("bAlternateSetting", ctypes.c_uint8),
    ("bNumEndpoints", ctypes.c_uint8), ("bInterfaceClass", ctypes.c_uint8),
    ("bInterfaceSubClass", ctypes.c_uint8), ("bInterfaceProtocol", ctypes.c_uint8),
    ("iInterface", ctypes.c_uint8), ("endpoint", ctypes.POINTER(_Endpoint)),
    ("extra", ctypes.c_void_p), ("extra_length", ctypes.c_int),
]


class _ConfigDescriptor(ctypes.Structure):
    pass


_ConfigDescriptor._fields_ = [
    ("bLength", ctypes.c_uint8), ("bDescriptorType", ctypes.c_uint8),
    ("wTotalLength", ctypes.c_uint16), ("bNumInterfaces", ctypes.c_uint8),
    ("bConfigurationValue", ctypes.c_uint8), ("iConfiguration", ctypes.c_uint8),
    ("bmAttributes", ctypes.c_uint8), ("bMaxPower", ctypes.c_uint8),
    ("interface", ctypes.POINTER(_Interface)),
    ("extra", ctypes.c_void_p), ("extra_length", ctypes.c_int),
]


class _DeviceDescriptor(ctypes.Structure):
    _fields_ = [
        ("bLength", ctypes.c_uint8), ("bDescriptorType", ctypes.c_uint8),
        ("bcdUSB", ctypes.c_uint16), ("bDeviceClass", ctypes.c_uint8),
        ("bDeviceSubClass", ctypes.c_uint8), ("bDeviceProtocol", ctypes.c_uint8),
        ("bMaxPacketSize0", ctypes.c_uint8), ("idVendor", ctypes.c_uint16),
        ("idProduct", ctypes.c_uint16), ("bcdDevice", ctypes.c_uint16),
        ("iManufacturer", ctypes.c_uint8), ("iProduct", ctypes.c_uint8),
        ("iSerialNumber", ctypes.c_uint8), ("bNumConfigurations", ctypes.c_uint8),
    ]


def _load_libusb():
    for name in ("libusb-1.0.so.0", "libusb-1.0.so"):
        try:
            return ctypes.CDLL(name)
        except OSError:
            pass
    found = ctypes.util.find_library("usb-1.0")
    if found:
        return ctypes.CDLL(found)
    raise RuntimeError("libusb-1.0 not found (install the libusb-1.0 package)")


class LibUsb:
    def __init__(self):
        self.lib = _load_libusb()
        L = self.lib
        L.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        L.libusb_init.restype = ctypes.c_int
        L.libusb_exit.argtypes = [ctypes.c_void_p]
        L.libusb_get_device_list.argtypes = [ctypes.c_void_p,
                                             ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))]
        L.libusb_get_device_list.restype = ctypes.c_ssize_t
        L.libusb_free_device_list.argtypes = [ctypes.POINTER(ctypes.c_void_p),
                                              ctypes.c_int]
        L.libusb_ref_device.argtypes = [ctypes.c_void_p]
        L.libusb_ref_device.restype = ctypes.c_void_p
        L.libusb_unref_device.argtypes = [ctypes.c_void_p]
        L.libusb_get_device_descriptor.argtypes = [ctypes.c_void_p,
                                                   ctypes.POINTER(_DeviceDescriptor)]
        L.libusb_get_device_descriptor.restype = ctypes.c_int
        L.libusb_get_bus_number.argtypes = [ctypes.c_void_p]
        L.libusb_get_bus_number.restype = ctypes.c_uint8
        L.libusb_get_device_address.argtypes = [ctypes.c_void_p]
        L.libusb_get_device_address.restype = ctypes.c_uint8
        L.libusb_open.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        L.libusb_open.restype = ctypes.c_int
        L.libusb_close.argtypes = [ctypes.c_void_p]
        L.libusb_get_config_descriptor.argtypes = [
            ctypes.c_void_p, ctypes.c_uint8,
            ctypes.POINTER(ctypes.POINTER(_ConfigDescriptor))]
        L.libusb_get_config_descriptor.restype = ctypes.c_int
        L.libusb_free_config_descriptor.argtypes = [ctypes.POINTER(_ConfigDescriptor)]
        L.libusb_set_auto_detach_kernel_driver.argtypes = [ctypes.c_void_p,
                                                           ctypes.c_int]
        L.libusb_claim_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
        L.libusb_claim_interface.restype = ctypes.c_int
        L.libusb_release_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
        L.libusb_interrupt_transfer.argtypes = [
            ctypes.c_void_p, ctypes.c_uint8, ctypes.c_void_p, ctypes.c_int,
            ctypes.POINTER(ctypes.c_int), ctypes.c_uint]
        L.libusb_interrupt_transfer.restype = ctypes.c_int
        L.libusb_error_name.argtypes = [ctypes.c_int]
        L.libusb_error_name.restype = ctypes.c_char_p
        self.ctx = ctypes.c_void_p()
        rc = L.libusb_init(ctypes.byref(self.ctx))
        if rc != 0:
            raise RuntimeError("libusb_init failed: %s" % self._err(rc))

    def _err(self, rc):
        name = self.lib.libusb_error_name(rc)
        return name.decode(errors="replace") if name else "error %d" % rc

    def close(self):
        if self.ctx:
            self.lib.libusb_exit(self.ctx)
            self.ctx = None

    def enumerate(self):
        """All USB devices, each with its own reference so the list can be freed."""
        listing = ctypes.POINTER(ctypes.c_void_p)()
        n = self.lib.libusb_get_device_list(self.ctx, ctypes.byref(listing))
        if n < 0:
            raise RuntimeError("libusb_get_device_list failed: %s" % self._err(n))
        out = []
        for i in range(n):
            dev = listing[i]
            desc = _DeviceDescriptor()
            if self.lib.libusb_get_device_descriptor(dev, ctypes.byref(desc)) != 0:
                continue
            out.append({
                "dev": self.lib.libusb_ref_device(dev),
                "bus": self.lib.libusb_get_bus_number(dev),
                "address": self.lib.libusb_get_device_address(dev),
                "vendor": desc.idVendor,
                "product": desc.idProduct,
            })
        self.lib.libusb_free_device_list(listing, 1)
        return out

    def find_config_interface(self, dev, preferred_endpoint=None):
        """(interface_number, endpoint_address) of the interrupt OUT endpoint on
        the HID configuration interface, or (None, None).

        The endpoint known for this vendor/product is preferred; if it is absent
        (some ids ship with different firmware), the first interrupt OUT endpoint
        on a class-3 / subclass-0 / protocol-0 interface is used instead."""
        cfg = ctypes.POINTER(_ConfigDescriptor)()
        if self.lib.libusb_get_config_descriptor(dev, 0, ctypes.byref(cfg)) != 0:
            return None, None
        candidates = []
        try:
            for i in range(cfg.contents.bNumInterfaces):
                iface = cfg.contents.interface[i]
                for a in range(iface.num_altsettings):
                    alt = iface.altsetting[a]
                    if not (alt.bInterfaceClass == 0x03
                            and alt.bInterfaceSubClass == 0x00
                            and alt.bInterfaceProtocol == 0x00):
                        continue
                    for e in range(alt.bNumEndpoints):
                        ep = alt.endpoint[e]
                        if (ep.bmAttributes & 0x03) != 0x03:  # not interrupt
                            continue
                        if ep.bEndpointAddress & 0x80:        # IN, not OUT
                            continue
                        if ep.bEndpointAddress == preferred_endpoint:
                            return alt.bInterfaceNumber, ep.bEndpointAddress
                        candidates.append((alt.bInterfaceNumber,
                                           ep.bEndpointAddress))
        finally:
            self.lib.libusb_free_config_descriptor(cfg)
        if candidates:
            return candidates[0]
        return None, None

    def open_pad(self, dev, iface):
        handle = ctypes.c_void_p()
        rc = self.lib.libusb_open(dev, ctypes.byref(handle))
        if rc != 0:
            raise RuntimeError("libusb_open failed: %s (add the udev rule or use sudo)"
                               % self._err(rc))
        self.lib.libusb_set_auto_detach_kernel_driver(handle, 1)
        rc = self.lib.libusb_claim_interface(handle, iface)
        if rc != 0:
            self.lib.libusb_close(handle)
            raise RuntimeError("cannot claim interface %d: %s (add the udev rule "
                               "or use sudo)" % (iface, self._err(rc)))
        return handle

    def release(self, handle, iface):
        if handle:
            self.lib.libusb_release_interface(handle, iface)
            self.lib.libusb_close(handle)

    def write_interrupt(self, handle, endpoint, data, timeout=1000):
        buf = ctypes.create_string_buffer(bytes(data), len(data))
        transferred = ctypes.c_int()
        rc = self.lib.libusb_interrupt_transfer(handle, endpoint, buf, len(data),
                                                ctypes.byref(transferred), timeout)
        if rc != 0:
            raise RuntimeError("interrupt write failed: %s" % self._err(rc))
        if transferred.value != len(data):
            raise RuntimeError("short write: %d of %d bytes"
                               % (transferred.value, len(data)))


def find_pads(usb):
    """Every CH57x-family device present, with its config interface if any."""
    pads = []
    for dev in usb.enumerate():
        vid, pid = dev["vendor"], dev["product"]
        if vid not in FAMILY_VENDORS:
            continue
        protocol, endpoint = device_info(vid, pid)
        iface = ep = None
        if protocol:
            iface, ep = usb.find_config_interface(dev["dev"], endpoint)
        pads.append({
            "bus": dev["bus"], "address": dev["address"],
            "vendor": vid, "product": pid, "protocol": protocol,
            "iface": iface, "endpoint": ep,
        })
        usb.lib.libusb_unref_device(dev["dev"])
    return pads


def open_pad(vendor=None, product=None):
    """Returns (usb, handle, pad) for the first programmable pad, or (None, None, None)."""
    usb = LibUsb()
    try:
        for dev in usb.enumerate():
            vid, pid = dev["vendor"], dev["product"]
            if vid not in FAMILY_VENDORS:
                usb.lib.libusb_unref_device(dev["dev"])
                continue
            if vendor is not None and vid != vendor:
                usb.lib.libusb_unref_device(dev["dev"])
                continue
            if product is not None and pid != product:
                usb.lib.libusb_unref_device(dev["dev"])
                continue
            protocol, endpoint = device_info(vid, pid)
            if protocol is None:
                usb.lib.libusb_unref_device(dev["dev"])
                continue
            iface, ep = usb.find_config_interface(dev["dev"], endpoint)
            if iface is None:
                usb.lib.libusb_unref_device(dev["dev"])
                continue
            handle = usb.open_pad(dev["dev"], iface)
            pad = {"bus": dev["bus"], "address": dev["address"], "vendor": vid,
                   "product": pid, "protocol": protocol, "iface": iface,
                   "endpoint": ep}
            usb.lib.libusb_unref_device(dev["dev"])
            return usb, handle, pad
    except Exception:
        usb.close()
        raise
    usb.close()
    return None, None, None


def write_reports(usb, handle, endpoint, messages, verbose=False):
    """Write the 64-byte reports to the interrupt OUT endpoint, 4 ms apart.

    The leading 64-zero report is the channel initialisation the reference
    implementation performs on every connection."""
    for m in [msg([])] + list(messages):
        if verbose:
            print("  -> " + m.hex())
        usb.write_interrupt(handle, endpoint, m)
        time.sleep(MSG_GAP)


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------

def cmd_detect(_args):
    usb = LibUsb()
    try:
        devices = find_pads(usb)
    finally:
        usb.close()
    if not devices:
        print("no CH57x pad found")
        return 1
    for dev in devices:
        vid = "%04x" % dev["vendor"]
        pid = "%04x" % dev["product"]
        where = "bus %d address %d" % (dev["bus"], dev["address"])
        if dev["protocol"] is None:
            print("%s:%s  %s  UNSUPPORTED chip (no protocol)" % (vid, pid, where))
            continue
        if dev["iface"] is None:
            print("%s:%s  %-10s  %s  no configuration interface" %
                  (vid, pid, dev["protocol"], where))
            continue
        print("%s:%s  %-10s  %s  config: interface %d, EP 0x%02x OUT" %
              (vid, pid, dev["protocol"], where, dev["iface"], dev["endpoint"]))
    return 0


def cmd_show_keys(_args):
    print("Modifiers: " + ", ".join(sorted(MODIFIERS)))
    print()
    print("Keys: " + ", ".join(sorted(KEYS, key=lambda k: (KEYS[k], k))))
    print()
    print("Custom key syntax (decimal HID usage): <101>")
    print()
    print("Media: " + ", ".join(sorted(MEDIA)))
    print()
    print("Mouse: click, rclick, mclick, click(left+right), move(dx,dy), "
          "drag(left,dx,dy), wheel(n), wheelup, wheeldown")
    print("       mouse modifiers: ctrl, shift, alt")
    print()
    print("LED modes (884x): off, backlight <color>, shock <color>, "
          "shock2 <color>, press <color>")
    print("LED colors: " + ", ".join(LED_COLORS))


def cmd_validate(args):
    config = load_config(args.config)
    rendered = render_config(config)
    protocol = args.protocol or protocol_for(args.vendor or 0x1189,
                                             args.product or 0x8890) or "884x"
    encode_profile(config, protocol)
    print("config is valid")
    print("  layout      : %s (%d keys, %d knobs)"
          % (rendered["layout"], rendered["rows"] * rendered["columns"],
             rendered["knobs"]))
    print("  orientation : %s" % rendered["orientation"])
    print("  layers      : %d" % len(rendered["layers"]))
    print("  messages    : %d" % len(encode_profile(config, protocol)[0]))
    return 0


def cmd_preview(args):
    config = load_config(args.config)
    protocol = args.protocol or _protocol_from_device() or "884x"
    messages, _ = encode_profile(config, protocol)
    print("# protocol %s, %d messages" % (protocol, len(messages)))
    for m in messages:
        print(m.hex())
    return 0


def cmd_upload(args):
    config = load_config(args.config)
    if args.active_layer is not None:
        config["active_layer"] = args.active_layer
    usb, handle, dev = open_pad(args.vendor, args.product)
    if handle is None:
        print("no programmable CH57x pad found. Plug it in with a USB data cable.",
              file=sys.stderr)
        return 1
    try:
        protocol = args.protocol or dev["protocol"]
        messages, rendered = encode_profile(config, protocol)
        print("device     : %04x:%04x (%s, bus %d address %d)"
              % (dev["vendor"], dev["product"], dev["protocol"],
                 dev["bus"], dev["address"]))
        print("config ep  : interface %d, EP 0x%02x OUT" % (dev["iface"],
                                                            dev["endpoint"]))
        print("layout     : %s, %d layer(s)" % (rendered["layout"],
                                                len(rendered["layers"])))
        print("writing %d reports ..." % len(messages))
        write_reports(usb, handle, dev["endpoint"], messages, verbose=args.verbose)
    finally:
        usb.release(handle, dev["iface"])
        usb.close()
    print("done")
    return 0


def cmd_led(args):
    usb, handle, dev = open_pad(args.vendor, args.product)
    if handle is None:
        print("no programmable CH57x pad found.", file=sys.stderr)
        return 1
    try:
        protocol = dev["protocol"]
        if protocol == "8890":
            messages = encode_led_8890(args.mode)
        else:
            messages = encode_led_884x(args.layer, args.mode, args.color)
        write_reports(usb, handle, dev["endpoint"], messages, verbose=args.verbose)
    finally:
        usb.release(handle, dev["iface"])
        usb.close()
    print("led written")
    return 0


def cmd_layer(args):
    usb, handle, dev = open_pad(args.vendor, args.product)
    if handle is None:
        print("no programmable CH57x pad found.", file=sys.stderr)
        return 1
    try:
        if dev["protocol"] != "8890":
            print("error: host layer selection is only implemented on the 8890 "
                  "(ch57x-2) family; this %s pad uses the physical layer switch."
                  % dev["protocol"], file=sys.stderr)
            return 1
        messages = encode_select_layer(args.layer)
        write_reports(usb, handle, dev["endpoint"], messages, verbose=args.verbose)
    finally:
        usb.release(handle, dev["iface"])
        usb.close()
    print("layer %d selected" % args.layer)
    return 0


def _protocol_from_device():
    usb = LibUsb()
    try:
        for dev in find_pads(usb):
            if dev["iface"] is not None:
                return dev["protocol"]
    finally:
        usb.close()
    return None


# --------------------------------------------------------------------------
# selftest — published byte vectors from both reference implementations
# --------------------------------------------------------------------------

def _hex(messages):
    out = []
    for m in messages:
        end = len(m)
        while end > 0 and m[end - 1] == 0:
            end -= 1
        out.append(list(m[:end]))
    return out


def _eq(actual, expected, label):
    if actual != expected:
        print("FAIL %s" % label)
        print("  expected: %s" % expected)
        print("  actual  : %s" % actual)
        raise SystemExit(1)


def cmd_selftest(_args):
    checks = 0

    def binding(protocol, layout, layer, target, action):
        return _hex(encode_binding(protocol, layout, layer, target, action))

    # --- device table
    _eq(protocol_for(0x1189, 0x8840), "884x", "device table 8840")
    _eq(protocol_for(0x1189, 0x8842), "884x", "device table 8842")
    _eq(protocol_for(0x1189, 0x8890), "8890", "device table 8890")
    _eq(protocol_for(0x514C, 0x8850), "884x", "device table 514c:8850")
    checks += 4

    # --- endpoints are per device, not per protocol
    _eq(device_info(0x1189, 0x8840), ("884x", 0x04), "endpoint 1189:8840")
    _eq(device_info(0x1189, 0x8850), ("884x", 0x04), "endpoint 1189:8850")
    _eq(device_info(0x514C, 0x8851), ("884x", 0x02), "endpoint 514c:8851 is 0x02")
    _eq(device_info(0x1189, 0x8890), ("8890", 0x02), "endpoint 1189:8890 is 0x02")
    _eq(device_info(0x514C, 0x8850), ("884x", 0x04), "endpoint 514c:8850")
    _eq(device_info(0x1234, 0x5678), (None, None), "unknown vid/pid")
    checks += 6

    # --- layouts (3-0 added for the knob-less 3-key pads)
    _eq(LAYOUT_BY_ID["3-0"][2:], (1, 3, 0), "layout 3-0 geometry")
    _eq(is_limited("3-0"), True, "3-0 is a limited model")
    _eq(is_limited("4-0"), False, "4-0 is not limited")
    _eq(layout_supported("3-0", "8890"), True, "3-0 supported on 8890")
    _eq(layout_supported("15-3", "8890"), False, "15-3 rejected on 8890")
    checks += 5

    # --- target ids
    cases = [
        (("884x", "15-3", ("key", 0, None)), 1),
        (("884x", "15-3", ("key", 14, None)), 15),
        (("884x", "15-3", ("knob", 0, "ccw")), 16),
        (("884x", "15-3", ("knob", 0, "press")), 17),
        (("884x", "15-3", ("knob", 0, "cw")), 18),
        (("884x", "15-3", ("knob", 2, "cw")), 24),
        (("884x", "12-4", ("knob", 3, "ccw")), 13),
        (("884x", "12-4", ("knob", 3, "cw")), 15),
        (("8890", "12-3", ("knob", 0, "cw")), 15),
    ]
    for (proto, layout, target), expected in cases:
        _eq(target_id(proto, layout, *target), expected,
            "target id %s %s %s" % (proto, layout, target))
        checks += 1

    # --- 884x encodings
    out = binding("884x", "15-3", 0, ("key", 0, None),
                  ("keys", {"steps": [{"mods": 0x01, "code": 0x04}], "delay": 1000}))
    _eq(out, [
        [0x03, 0xFE, 0x01, 0x01, 0x01, 0, 0, 0, 0, 0, 0x01, 0x01, 0x04],
        [0x03, 0xFE, 0x01, 0x01, 0x05, 0xE8, 0x03],
        [0x03, 0xAA, 0xAA], [0x03, 0xFD, 0xFE, 0xFF], [0x03, 0xAA, 0xAA],
    ], "884x ctrl-a delay 1000")
    checks += 1

    out = binding("884x", "15-3", 0, ("key", 0, None),
                  ("keys", {"steps": [{"mods": 0, "code": 0x04}], "delay": 0}))
    _eq(len(out), 4, "884x plain key message count")
    checks += 1

    out = binding("884x", "15-3", 1, ("key", 2, None),
                  ("keys", {"steps": [{"mods": 0x08, "code": None}], "delay": 0}))
    _eq(out[0], [0x03, 0xFE, 0x03, 0x02, 0x01, 0, 0, 0, 0, 0, 0x00, 0x08],
        "884x lone modifier count 0")
    checks += 1

    out = binding("884x", "15-3", 0, ("knob", 0, "cw"), ("media", 0xE9))
    _eq(out[0], [0x03, 0xFE, 18, 0x01, 0x02, 0, 0, 0, 0, 0, 0, 0xE9],
        "884x media on knob")
    checks += 1

    out = binding("884x", "15-3", 0, ("key", 2, None),
                  ("click", {"buttons": 0x01, "mods": 0}))
    _eq(out[0], [0x03, 0xFE, 0x03, 0x01, 0x03, 0, 0, 0, 0, 0, 0x01, 0x00, 0x01],
        "884x mouse click")
    checks += 1

    out = binding("884x", "15-3", 0, ("key", 3, None),
                  ("move", {"dx": 10, "dy": -5, "mods": 0}))
    _eq(out[0], [0x03, 0xFE, 0x04, 0x01, 0x03, 0, 0, 0, 0, 0,
                 0x05, 0x00, 0x00, 0x0A, 0xFB], "884x mouse move")
    checks += 1

    out = binding("884x", "15-3", 0, ("key", 4, None),
                  ("wheel", {"delta": 3, "mods": 0}))
    _eq(out[0], [0x03, 0xFE, 0x05, 0x01, 0x03, 0, 0, 0, 0, 0,
                 0x03, 0x00, 0x00, 0x00, 0x00, 0x03], "884x mouse wheel")
    checks += 1

    # --- 884x LED
    _eq(_hex(encode_led_884x(0, "backlight", "cyan")),
        [[0x03, 0xFE, 0xB0, 0x01, 0x08, 0, 0, 0, 0, 0, 0x01, 0x00, 0x51],
         [0x03, 0xFD, 0xFE, 0xFF]], "884x led backlight cyan")
    checks += 1
    for mode, color, expected in [
        ("off", "red", 0x00), ("backlight", "white", 0x05),
        ("backlight", "red", 0x11), ("backlight", "blue", 0x61),
        ("shock", "red", 0x12), ("shock2", "green", 0x43),
        ("press", "purple", 0x74),
    ]:
        _eq(led_code(mode, color), expected, "led code %s %s" % (mode, color))
        checks += 1

    # --- 8890 encodings
    out = binding("8890", "12-3", 0, ("key", 0, None),
                  ("keys", {"steps": [{"mods": 0x01, "code": 0x04}], "delay": 0}))
    _eq(out, [
        [0x03, 0xFE, 0x01, 0x01, 0x01],
        [0x03, 0x01, 0x11, 0x01],
        [0x03, 0x01, 0x11, 0x01, 0x01, 0x01, 0x04],
        [0x03, 0xAA, 0xAA],
    ], "8890 ctrl-a")
    checks += 1

    out = binding("8890", "12-3", 0, ("key", 1, None), ("media", 0xE9))
    _eq(out, [[0x03, 0xFE, 0x01, 0x01, 0x01], [0x03, 0x02, 0x12, 0xE9],
              [0x03, 0xAA, 0xAA]], "8890 media")
    checks += 1

    out = binding("8890", "12-3", 0, ("key", 2, None),
                  ("click", {"buttons": 0x01, "mods": 0}))
    _eq(out, [[0x03, 0xFE, 0x01, 0x01, 0x01], [0x03, 0x03, 0x13, 0x01],
              [0x03, 0xAA, 0xAA]], "8890 mouse click")
    checks += 1

    out = binding("8890", "12-3", 2, ("knob", 0, "cw"), ("media", 0xE9))
    _eq(out[0], [0x03, 0xFE, 0x03, 0x01, 0x01], "8890 layer in start message")
    _eq(out[1], [0x03, 15, 0x32, 0xE9], "8890 tag/id in payload")
    checks += 2

    # --- active layer is written last (the pad makes the last-written layer live)
    cfg = {"layout": "3-0", "active_layer": 2, "layers": [
        {"buttons": [["a", "b", "c"]]},
        {"buttons": [["d", "e", "f"]]},
        {"buttons": [["g", "h", "i"]]},
    ]}
    msgs, _ = encode_profile(cfg, "8890")
    _eq(msgs[-2][2] >> 4, 2, "active layer written last")
    cfg["active_layer"] = 1
    msgs, _ = encode_profile(cfg, "8890")
    _eq(msgs[-2][2] >> 4, 1, "active layer 1 written last")
    checks += 2

    # --- 8890 host layer selection
    _eq(_hex(encode_select_layer(1)), [[0x03, 0xA1, 0x01]], "8890 select layer 1")
    _eq(_hex(encode_select_layer(3)), [[0x03, 0xA1, 0x03]], "8890 select layer 3")
    try:
        encode_select_layer(4)
        raise SystemExit("FAIL layer 4 was accepted")
    except ValueError:
        checks += 1
    checks += 2

    out = binding("8890", "12-3", 0, ("key", 3, None),
                  ("move", {"dx": 10, "dy": -5, "mods": 0}))
    _eq(out[1], [0x03, 0x04, 0x13, 0x00, 0x0A, 0xFB], "8890 mouse move")
    checks += 1

    out = binding("8890", "12-3", 0, ("key", 4, None),
                  ("wheel", {"delta": 3, "mods": 0}))
    _eq(out[1], [0x03, 0x05, 0x13, 0x00, 0x00, 0x00, 0x03], "8890 mouse wheel")
    checks += 1

    # --- limits / validation
    try:
        encode_binding("8890", "12-3", 0, ("key", 0, None),
                       ("keys", {"steps": [{"mods": 0, "code": 4}] * 6, "delay": 0}))
        raise SystemExit("FAIL 8890 6-step sequence was accepted")
    except ValueError:
        checks += 1

    try:
        encode_binding("884x", "15-3", 1, ("key", 4, None),
                       ("keys", {"steps": [{"mods": 0, "code": 4}], "delay": 6001}))
        raise SystemExit("FAIL 6001 ms delay was accepted")
    except ValueError as exc:
        if "Layer 2, Key 5" not in str(exc):
            raise SystemExit("FAIL delay error does not name the key: %s" % exc)
        checks += 1

    try:
        encode_binding("884x", "3-1", 0, ("key", 0, None),
                       ("keys", {"steps": [{"mods": 0, "code": 4},
                                           {"mods": 0x08, "code": 5}], "delay": 0}))
        raise SystemExit("FAIL 3x1 second-step modifier was accepted")
    except ValueError:
        checks += 1

    # --- parser round-trips
    for text, expected in [
        ("ctrl-a", ("keys", {"steps": [{"mods": 1, "code": 4}], "delay": 0})),
        ("win-r,c,m,d,enter", ("keys", {"steps": [
            {"mods": 8, "code": 0x15}, {"mods": 0, "code": 0x06},
            {"mods": 0, "code": 0x10}, {"mods": 0, "code": 0x07},
            {"mods": 0, "code": 0x28}], "delay": 0})),
        ("{delay(100)}a", ("keys", {"steps": [{"mods": 0, "code": 4}], "delay": 100})),
        ("ctrl-click(middle)", ("click", {"buttons": 4, "mods": 1})),
        ("wheelup", ("wheel", {"delta": 1, "mods": 0})),
        ("drag(left+right,5,-3)", ("drag", {"buttons": 3, "dx": 5, "dy": -3, "mods": 0})),
        ("move(-10,0)", ("move", {"dx": -10, "dy": 0, "mods": 0})),
        ("volumeup", ("media", 0xE9)),
    ]:
        _eq(parse_action(text), expected, "parse %r" % text)
        checks += 1

    for bad in ["a1", "a+", "boom", "{delay}a", "ctrl-move(200,0)", ""]:
        try:
            parse_action(bad)
            raise SystemExit("FAIL %r was accepted" % bad)
        except ParseError:
            checks += 1

    print("selftest OK: %d checks passed" % checks)
    return 0


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def build_parser():
    parser = argparse.ArgumentParser(
        prog="ch57x.py",
        description="Program CH57x USB macro pads (SIKAI CASE MINI KeyBoard) "
                    "on Linux. Pure stdlib, no external tools.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("detect", help="list connected pads and their protocol")

    sub.add_parser("show-keys", help="list key names, modifiers and media keys")

    p = sub.add_parser("validate", help="validate a config file")
    p.add_argument("config")
    p.add_argument("--protocol", choices=["884x", "8890"])
    p.add_argument("--vendor", type=lambda x: int(x, 0))
    p.add_argument("--product", type=lambda x: int(x, 0))

    p = sub.add_parser("preview", help="encode a config and print the messages")
    p.add_argument("config")
    p.add_argument("--protocol", choices=["884x", "8890"])
    p.add_argument("--vendor", type=lambda x: int(x, 0))
    p.add_argument("--product", type=lambda x: int(x, 0))

    p = sub.add_parser("upload", help="write a config to the pad")
    p.add_argument("config")
    p.add_argument("--active-layer", type=int, choices=[1, 2, 3],
                   help="make this layer the live one (written last)")
    p.add_argument("--protocol", choices=["884x", "8890"])
    p.add_argument("--vendor", type=lambda x: int(x, 0))
    p.add_argument("--product", type=lambda x: int(x, 0))
    p.add_argument("--verbose", action="store_true", help="print each report")

    p = sub.add_parser("led", help="set the LED (884x: layer mode color; 8890: mode)")
    p.add_argument("mode", help="884x: off|backlight|shock|shock2|press; 8890: number")
    p.add_argument("color", nargs="?", default="red",
                   help="884x colour (white red orange yellow green cyan blue purple)")
    p.add_argument("--layer", type=int, default=0, help="884x layer 0-2")
    p.add_argument("--vendor", type=lambda x: int(x, 0))
    p.add_argument("--product", type=lambda x: int(x, 0))
    p.add_argument("--verbose", action="store_true")

    p = sub.add_parser("layer", help="8890: select the active layer from the host (1-3)")
    p.add_argument("layer", type=int)
    p.add_argument("--vendor", type=lambda x: int(x, 0))
    p.add_argument("--product", type=lambda x: int(x, 0))
    p.add_argument("--verbose", action="store_true")

    sub.add_parser("selftest", help="run the reference protocol vectors")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    handlers = {
        "detect": cmd_detect,
        "show-keys": cmd_show_keys,
        "validate": cmd_validate,
        "preview": cmd_preview,
        "upload": cmd_upload,
        "led": cmd_led,
        "layer": cmd_layer,
        "selftest": cmd_selftest,
    }
    try:
        return handlers[args.command](args)
    except (ValueError, ParseError, RuntimeError, OSError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
