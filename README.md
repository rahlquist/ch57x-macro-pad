# ch57x-macro-pad

Program CH57x-family USB macro keypads from Linux — no vendor software, no
Windows, no Python packages to install.

These are the little 3–15 key pads with optional rotary knobs sold as
**SIKAI CASE "MINI KeyBoard"**, ESERGY FORT, BRIMFORD, and countless unbranded
listings on Amazon and AliExpress. Their official configuration tool is a
Windows `.exe`; this replaces it with one Python file.

Bindings are written into the **pad's own memory**, so once programmed the keys
work on any machine — Linux, macOS, Windows — with no software running.

```console
$ python3 scripts/ch57x.py detect
1189:8890  8890   bus 3 address 6   config: interface 1, EP 0x02 OUT

$ python3 scripts/ch57x.py upload my-config.yaml
device     : 1189:8890 (8890, bus 3 address 6)
config ep  : interface 1, EP 0x02 OUT
layout     : 3-0, 3 layer(s)
writing 41 reports ...
done
```

## Supported devices

| USB ID | Protocol | Configuration pipe | Notes |
|---|---|---|---|
| `1189:8840` | `884x` | interrupt OUT EP `0x04` | full features: 18-step macros, delays, per-layer LEDs |
| `1189:8842` | `884x` | interrupt OUT EP `0x04` | same |
| `1189:8850` | `884x` | interrupt OUT EP `0x04` | same |
| `514c:8851` | `884x` | interrupt OUT EP `0x02` | same protocol, **different endpoint** |
| `1189:8890` | `8890` | interrupt OUT EP `0x02` | max 12 keys / 3 knobs, 5-step macros, no delays, no LED control |
| `514c:8850` | `884x` | interrupt OUT EP `0x04` | 6-key + 1-knob pad; verified on hardware. The reference tool maps this id to a third model (ch57x-3, `0xFD` framing); the tested unit accepted the 884x (`0xFE`) framing. Other units may be ch57x-3. |

The endpoint is **per device, not per protocol** — `514c:8851` uses `0x02` while
the other 884x ids use `0x04`. If the expected endpoint is missing, the tool
falls back to the first interrupt OUT endpoint on a class-3 / subclass-0 /
protocol-0 interface and reports what it picked.

Run `python3 scripts/ch57x.py detect` for what is actually plugged in.

## Requirements

- **Linux.** The tool drives USB through the system `libusb-1.0` (present
  wherever `lsusb` works). There is no `pyusb`/`hidapi` dependency.
- **Python 3.8+**, standard library only.
- **A data cable.** Charge-only cables, Bluetooth and 2.4 GHz links cannot be
  used for programming.
- One-time udev rule for unprivileged access (or just use `sudo`).

## Install

```bash
git clone https://github.com/rahlquist/ch57x-macro-pad.git
cd ch57x-macro-pad

sudo install -m 644 assets/50-usb-macrokeyboard.rules /etc/udev/rules.d/
sudo udevadm control --reload && sudo udevadm trigger
# then unplug / replug the pad
```

## Usage

```bash
python3 scripts/ch57x.py detect                    # what's connected, which protocol
python3 scripts/ch57x.py show-keys                 # key names, modifiers, media keys
python3 scripts/ch57x.py validate my-config.yaml   # parse + validate, no device needed
python3 scripts/ch57x.py preview  my-config.yaml   # encode and print the USB messages
python3 scripts/ch57x.py upload   my-config.yaml   # write the profile to the pad
python3 scripts/ch57x.py upload my-config.yaml --active-layer 2
python3 scripts/ch57x.py led 1 "backlight cyan"    # 884x only
python3 scripts/ch57x.py selftest                  # replay reference byte vectors
```

`upload` writes **all layers, every key, every knob direction and the LEDs**, and
overwrites whatever is on the pad. There is no read-back — keep your config file,
it is the only copy.

## Configuration

YAML (or JSON). The action vocabulary matches the well-known
[`ch57x-keyboard-tool`](https://github.com/kriomant/ch57x-keyboard-tool), so
existing configs port over unchanged.

```yaml
layout: 6-1                 # 15-3, 12-4, 12-3, 12-2, 9-2, 6-1, 4-0, 3-1, 3-0
orientation: normal         # normal | upsidedown | clockwise | counterclockwise
active_layer: 1             # which layer is live afterwards (see below)

layers:
  - buttons:
      - ["ctrl-c", "ctrl-v", "ctrl-x"]
      - ["{delay(100)}left,a,right", "win-r,c,m,d,enter", "play"]
    knobs:
      - {ccw: volumedown, press: mute, cw: volumeup}
```

Actions:

| Action | Example |
|---|---|
| Key / combo | `a`, `ctrl-c`, `ctrl-alt-del`, `win-r` |
| Sequence | `h,e,l,l,o` |
| Macro with delay | `{delay(100)}a,b,c` (max 6000 ms, 884x only) |
| Lone modifier | `ctrl`, `shift-alt` |
| Raw HID usage | `<101>` |
| Media | `play`, `next`, `prev`, `mute`, `volumeup`, `volumedown`, `calculator`, `screenlock`, … |
| Mouse | `click`, `rclick`, `wheel(3)`, `move(10,0)`, `drag(left,10,0)`, `ctrl-click(middle)` |

See `scripts/example-mapping.yaml` and `scripts/example-mapping-3key.yaml`.

### Which layer is live

Pads with a physical layer switch use it. The **`8890` family has no switch** —
the firmware makes the *last layer written* the live one, so a plain upload
leaves layer 3 active. Set `active_layer: N` (or `upload --active-layer N`) to
land on the layer you actually want.

## How it works

The pad is a USB composite device. The configuration channel is **not** a HID
report interface you can reach through `/dev/hidraw` — on the `8890` it is a
bare interrupt OUT pipe with no hidraw node at all. The tool therefore talks to
`libusb-1.0` directly (through `ctypes`, so still zero Python dependencies),
finds the interface carrying the interrupt OUT endpoint, and writes 64-byte
reports with a 4 ms gap.

Full byte-level protocol notes, including the verified message encodings, are in
[`references/protocol.md`](references/protocol.md). A design overview with the
option matrix and the evidence for every claim is in
[`docs/OVERVIEW.md`](docs/OVERVIEW.md).

## Tested on hardware

| Device | Result |
|---|---|
| `1189:8890`, 3 keys, no knob | keys bound to `ctrl-c`/`ctrl-v`/`ctrl-x` copied, pasted and cut; `active_layer` verified |
| `514c:8850`, 6 keys + 1 knob | keys 1–6 emitted `a`–`f`; knob counterclockwise `g`, press `h`, clockwise `i`, one event per detent |

Everything else in the table above is supported on the strength of the USB
descriptor shape and the reference implementations' device lists, but has not
been exercised on physical hardware here. Treat `selftest` as proof the
encoders are right — not as proof your particular pad agrees.

## Known limitations

- **No read-back and no ACK.** The firmware never confirms a write or reports
  its configuration. `upload` printing `done` means libusb accepted the
  transfers — not that the firmware applied them. A key press is the only proof.
- **`8890` limits**: 12 keys / 3 knobs, 5 steps per macro, no delays, no LED
  control.
- **3-key boards** only accept modifiers on the first step of a sequence.
- **`layer N` (host layer select, `03 A1 N`) is unverified.** It is documented
  for the `8890` family by a third-party project but had no effect on the unit
  tested here. Prefer `active_layer`.
- **Vendor IDs are ambiguous.** The same USB ID can ship with different
  firmware dialects. `selftest` proves the encoder; only a key press proves your
  unit. Keep a config that you can re-upload.

## Security

- No network access, no telemetry, no files read outside `/sys`, `/dev/bus/usb`
  and the config you pass it.
- The tool only writes to the pad's configuration endpoint.
- `--verbose` prints the USB reports it sends; nothing else is logged.

## Credits

The protocol was reverse-engineered by others; this is an independent
reimplementation in Python:

- [kriomant/ch57x-keyboard-tool](https://github.com/kriomant/ch57x-keyboard-tool) (MIT)
- [renanborgez/sikai-macos-mini-keyboard-configurator](https://github.com/renanborgez/sikai-macos-mini-keyboard-configurator) (MIT)
- Host layer-select and read-back commands: [visiuun/VMacropad](https://github.com/visiuun/VMacropad) and [jvspier/macropad-rebind](https://github.com/jvspier/macropad-rebind) protocol notes

`python3 scripts/ch57x.py selftest` replays both reference projects' published
byte vectors, so the encoders are checked against code written by someone else.

## License

MIT — see [LICENSE](LICENSE).
