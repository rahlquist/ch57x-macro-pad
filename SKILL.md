---
name: ch57x-macro-pad
description: Program SIKAI CASE CH57x USB macro pads on Linux.
version: 1.7.0
author: Hermes Agent
license: MIT
metadata:
  hermes:
    tags: [usb, hid, macro-pad, sikai, ch57x, libusb, hardware]
    related_skills: [remote-host-access]
---

# CH57x macro pad programming on Linux

Programs SIKAI CASE "MINI KeyBoard" and every other CH57x-based USB macro pad
(ESERGY FORT, BRIMFORD, unbranded Amazon/AliExpress pads). Replaces the
Windows-only SIKAI `MINI KeyBoard.exe`.

Settings are written into the pad's **own memory**, so they keep working on
any computer afterwards — no software running, no driver, any OS.

## When to Use

- The user wants to reprogram a SIKAI CASE / CH57x macro keypad (keys, macros,
  media keys, mouse actions, LED modes) from Linux.
- A CH57x pad is plugged in and `lsusb` shows `1189:88xx` or `514c:88xx`.
- A Windows-only vendor configurator has to be replaced, or a config has to be
  ported from `ch57x-keyboard-tool` / Mini Key.

## What is in this skill

- `scripts/ch57x.py` — the whole tool. **Pure Python 3 stdlib** (ctypes only):
  no hidapi, no pyusb, no third-party packages. Drives the pad's USB interrupt
  OUT endpoint through the system `libusb-1.0`.
- `scripts/example-mapping.yaml` — annotated config (6-key + knob).
- `scripts/example-mapping-3key.yaml` — the validated 3-key, no-knob config.
- `references/protocol.md` — byte-level protocol tables (report framing, key
  and knob IDs, action encodings, LED codes) for debugging or adding a chip.
- `assets/50-usb-macrokeyboard.rules` — udev rule so you don't need root.

## Supported devices

| USB ID | Protocol | Configuration pipe | Notes |
|---|---|---|---|
| `1189:8840` | `884x` | interrupt OUT EP `0x04` | full features: 18-step macros, delays, per-layer LEDs |
| `1189:8842` | `884x` | interrupt OUT EP `0x04` | same |
| `1189:8850` | `884x` | interrupt OUT EP `0x04` | same |
| `514c:8851` | `884x` | interrupt OUT EP `0x02` | same protocol, **different endpoint** |
| `1189:8890` | `8890` | interrupt OUT EP `0x02` | max 12 keys / 3 knobs, 5 steps, no delay, no LED control |
| `514c:8850` | `884x` | interrupt OUT EP `0x04` | 6-key + 1 knob. Verified on hardware (keys 1–6 → `a`–`f`, knob CCW/press/CW → `g`/`h`/`i`). The reference tool maps this id to its third model (ch57x-3, `0xFD` framing); the tested unit accepted the 884x (`0xFE`) framing. Other units may be ch57x-3 — probe before trusting a profile. |

The endpoint is **per device, not per protocol**: `514c:8851` uses `0x02` while the
other 884x ids use `0x04`. `detect` reports the endpoint it found.

Check what is plugged in (reports bus/address, protocol and the config pipe):

```bash
python3 scripts/ch57x.py detect
```

## First-time setup (per host, needs root once)

The tool opens the pad's USB device node, which is `root:root 0664` by
default. Install the udev rule, then unplug/replug the pad:

```bash
sudo install -m 644 assets/50-usb-macrokeyboard.rules /etc/udev/rules.d/50-usb-macrokeyboard.rules
sudo udevadm control --reload && sudo udevadm trigger
```

`TAG+="uaccess"` grants the logged-in user an ACL on `/dev/bus/usb/BBB/DDD`.
If the host has no active systemd-logind session, use
`MODE="0660", GROUP="<the user's dialout/serial group>"` instead. Without the
rule the tool fails at `libusb_open` with "add the udev rule or use sudo".

Also required: the `libusb-1.0` shared library (the one `lsusb` links against —
present on essentially every desktop Linux). `sudo` works too, but the rule is
the durable fix.

## Commands

```bash
python3 scripts/ch57x.py detect                 # what's connected, which protocol
python3 scripts/ch57x.py show-keys              # key names, modifiers, media keys
python3 scripts/ch57x.py validate my-config.yaml # parse + validate, no device needed
python3 scripts/ch57x.py preview my-config.yaml  # encode and dump the USB messages
python3 scripts/ch57x.py upload my-config.yaml   # write to the pad
python3 scripts/ch57x.py upload my-config.yaml --active-layer 2   # make layer 2 live
python3 scripts/ch57x.py layer 2                # 8890: host layer select (unverified)
python3 scripts/ch57x.py led 1 "backlight cyan"  # 884x only; 8890: led 1
python3 scripts/ch57x.py selftest               # run the reference byte vectors
```

`upload` writes **all 3 layers, every key, every knob direction, and the LEDs**.
It overwrites whatever is in the pad. The pad never acknowledges a write, so
`done` only means libusb accepted every transfer — verify with a key press.

## Config format

YAML (or JSON — anything `json.load` accepts). Same vocabulary as the
well-known `ch57x-keyboard-tool`, so existing configs port over.

```yaml
layout: 6-1                 # model: 15-3, 12-4, 12-3, 12-2, 9-2, 6-1, 4-0, 3-1, 3-0
orientation: normal         # normal | upsidedown | clockwise | counterclockwise
active_layer: 1             # which layer is live afterwards (see below)
rows: 2                     # optional if layout: is given
columns: 3
knobs: 1
layers:
  - led: {mode: backlight, color: cyan}   # 884x only, per layer
    buttons:
      - ["ctrl-a", "e", "f"]
      - ["g", "h", "i"]
    knobs:
      - {ccw: volumedown, press: mute, cw: volumeup}
  - buttons: [[null, null, null], [null, null, null]]
    knobs: [{ccw: null, press: null, cw: null}]
```

- `buttons` is a grid in the orientation you hold the pad; `null` leaves a key
  unbound. `knobs` lists knobs left-to-right with `ccw` / `press` / `cw`.
- Every key supports the same actions: keyboard, media, mouse.
- `active_layer` (or `upload --active-layer N`) sets which layer is live after
  the upload. Equivalent to putting that layer last in `layers:`.

### Action syntax

| Action | Example |
|---|---|
| Key / combo | `a`, `ctrl-c`, `ctrl-alt-del`, `win-r` |
| Sequence | `h,e,l,l,o`, `win-r,c,m,d,enter` |
| With delay | `{delay(100)}left,a,right` (max 6000 ms, 884x only) |
| Lone modifier | `ctrl`, `shift-alt` |
| Custom HID code | `<101>` (decimal usage) |
| Media | `play`, `next`, `prev`, `mute`, `volumeup`, `volumedown`, `stop`, `calculator`, `webpagehome`, `screenlock`, `brightnessup` |
| Mouse click | `click`, `rclick`, `mclick`, `click(left+right)`, `ctrl-click(middle)` |
| Mouse move | `move(10,0)`, `ctrl-move(-5,10)` (range -128..127) |
| Mouse drag | `drag(left,10,0)`, `shift-drag(left+right,0,10)` |
| Mouse wheel | `wheel(3)`, `wheelup`, `wheeldown`, `ctrl-wheel(1)` |

Modifiers: `ctrl` `shift` `alt`/`opt` `win`/`cmd`, plus `rctrl` `rshift`
`ralt` `rwin`. Mouse actions only take `ctrl` `shift` `alt`.

LED modes (884x): `off`, `backlight <color>`, `shock <color>`,
`shock2 <color>`, `press <color>`; colors `white red orange yellow green
cyan blue purple`.

## Pitfalls

- **Programming needs the USB cable.** Bluetooth / 2.4 GHz links cannot be
  programmed.
- **Use a data cable**, not charge-only.
- **8890 limits**: 12 keys / 3 knobs, 5 steps per sequence, no delay, no LED
  control. The 8890 `led` command only takes a raw mode number (`led 1`).
- **3-key boards** (with or without a knob) only accept modifiers on the *first*
  step of a sequence (`ctrl-alt-del,1,2` works; `ctrl-alt-del,alt-1,2` does not).
- **Keys are physical, not characters.** With a non-QWERTY layout, name the key
  as it appears on QWERTY.
- **No ACK — `done` is transport-only.** The pad never acknowledges a write, so
  `upload` printing `done` means only that libusb accepted every 64-byte
  transfer; it is **not** proof the firmware applied them. The only real
  verification is a key press: read the pad's evdev events and check the
  emitted codes match the config (see `references/protocol.md`). Keep the
  config file — it is the only copy of what should be in the pad.
- **Layer switch**: bindings are per layer. Pads with a physical switch or
  button use it (the 6-key `514c:8850` has a `LAYER` button); the
  **8890 (ch57x-2) family has no switch** — the firmware makes the *last
  layer written* live. A plain `upload` writes layers 1→3 and therefore leaves
  layer 3 active, which is why a freshly uploaded pad seems to do nothing when
  layer 3 holds media keys. Set `active_layer: 1` (or
  `upload --active-layer 1`) to land on the layer you actually want.
  *Verified on a 3-key 1189:8890*: `active_layer: 2` made key 1 emit `d`.
- **`layer N` (host layer select, `03 A1 N`) is unverified.** Documented for
  ch57x-2 by a third-party implementation, but on the tested 3-key 8890 it had
  no effect. Prefer `active_layer`.
- **The config channel is not a hidraw interface.** On the 8890 it is a bare
  interrupt OUT endpoint (EP `0x02`, interface 1) with **no `/dev/hidraw` node
  at all** — a 4-interface pad shows only 3 hidraw nodes. Do not build on
  hidraw/hidapi; use libusb interrupt writes. `detect` prints the interface and
  EP so you can confirm the pipe before writing anything. If `detect` finds the
  pad but no config interface, confirm the pipe with `lsusb -v -d <id>` and look
  for a class-3 / subclass-0 / protocol-0 interface carrying an interrupt OUT
  endpoint — that endpoint is the config pipe, hidraw node or not.
- **Never send `03 FC <a> <b>` (geometry declaration) unless deliberately
  re-declaring the pad.** The firmware then drives only that many keys: a 12-key
  pad told `(3, 1)` lights three keys and ignores the other nine, which looks
  exactly like broken hardware. Bindings survive; only the declared geometry
  changes. The recognised pairs contain no `(3, 0)`, so a 3-key no-knob pad has
  no geometry record of its own.
- **Compare protocol vectors ignoring trailing zero padding.** Every message is
  zero-padded to 64 bytes and both reference tools pad identically, so a naive
  byte-diff reports false mismatches on the tail. Strip trailing zeros before
  comparing, or you will "fix" a correct encoder.
- **Read-back is unverified, not impossible — don't overclaim.** The tested
  8890 never answered a read, but a third-party protocol note documents `0xFA`
  returning the key configuration over HID on the 884x family. Say "no
  read-back on this chip", never "the firmware cannot report its
  configuration".
- **Key remappers will hide the pad's events.** `keyd`, `input-remapper` and
  similar daemons `EVIOCGRAB` input devices, so a direct read of the pad's
  `/dev/input/event*` nodes returns nothing even when the pad works. Capture the
  daemon's *virtual* keyboard instead (keyd: `keyd virtual keyboard`; check
  `/proc/bus/input/devices` for `Handlers=`), or stop the daemon first.
- **The udev rule matches exact VID:PID pairs — one line per device.** A rule
  for `1189:8850` grants nothing to `514c:8850`; the symptom is
  `libusb_open failed: LIBUSB_ERROR_ACCESS` even though a rule file exists and
  was installed. After installing, confirm access on the actual node
  (`getfacl -p /dev/bus/usb/BBB/DDD | grep '^user:'`) before retrying — a replug
  does not apply a rule that was never installed, and an installed-but-stale
  rule looks identical from the error message.
- **Verify the transport against the live device before trusting a write path.**
  `detect` must report a config interface and EP; if it reports none, stop —
  the write cannot work, whatever the protocol code says.
- **A successful write is not a working dialect.** Dialects differ by write
  command (`0xFE` ch57x-1, `0xFD` ch57x-3, per-key framing ch57x-2) and a pad
  silently accepts the wrong one. After adding a device id, prove it with one
  distinctive letter per key before uploading a real profile; if nothing types,
  suspect the other dialect rather than "broken hardware". Procedure in
  `references/protocol.md` → *Adding a device id*.
- If `detect` finds the pad but reports no configuration interface, the pad is
  probably connected over Bluetooth/2.4 GHz rather than the USB cable.

## How it works (short)

The pad is a USB composite device. The configuration channel is a HID
interface (class 3, subclass 0, protocol 0) carrying one interrupt OUT
endpoint — `0x04` on the 884x family, `0x02` on the 8890. It is not a normal
hidraw interface, so `ch57x.py` walks the USB config descriptor with
`libusb-1.0` (via ctypes), claims that interface, and writes the 64-byte
reports with a 4 ms gap. See `references/protocol.md` for the byte formats.

Protocol reimplemented from `kriomant/ch57x-keyboard-tool` (MIT) and
`renanborgez/sikai-macos-mini-keyboard-configurator` (MIT); `selftest` runs
both projects' published byte vectors.
