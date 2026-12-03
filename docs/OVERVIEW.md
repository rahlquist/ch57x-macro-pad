# Design overview

Companion to the README: what the tool actually does, why it is built the way it
is, and the evidence behind every claim.

## 1. How it works

### The channel

The pad is a USB composite device: one or more HID keyboard/mouse interfaces plus
a **configuration channel**. That channel is the reason the vendor ships a
Windows `.exe` — it is not a normal HID input device.

On the `8890` family the configuration channel is a HID interface whose *only*
endpoint is an interrupt OUT pipe (endpoint `0x02`). There is **no `/dev/hidraw`
node for it at all**: `/sys/class/hidraw` shows only the keyboard/mouse
interfaces. So the usual "write to the HID device node" approach cannot reach it.
The well-known `ch57x-keyboard-tool` solves this with libusb; this tool does the
same, but through `ctypes` so there is still nothing to `pip install`.

On the `884x` family the channel is an interrupt OUT endpoint (`0x04`, or `0x02`
for `514c:8851`) on an interface with class `3` / subclass `0` / protocol `0`.

### Finding it

1. Enumerate USB devices with libusb, keep those whose vendor id is `0x1189` or
   `0x514c`.
2. Look up vendor/product in the device table for the protocol and the expected
   endpoint.
3. Walk the configuration descriptor for an interface with class `3` /
   subclass `0` / protocol `0` that carries an interrupt **OUT** endpoint. The
   expected endpoint is preferred; if it is absent, the first qualifying
   endpoint is used, because vendor ids are reused across firmwares.
4. Open the device, auto-detach any kernel driver, claim the interface.

### Writing

A session is: one 64-byte zero report (channel initialisation, as the reference
implementation does), then the encoded bindings, then the per-binding commit
sequence, with a 4 ms gap between reports. The report size, framing and commit
rules differ between the two protocols — see `references/protocol.md`.

### Design decisions and why

| Decision | Why |
|---|---|
| libusb via `ctypes`, not `pyusb`/`hidapi` | The channel is not a hidraw report interface on the `8890`; and a config tool that needs `pip install` is worse than one that needs nothing. `libusb-1.0` is already present wherever `lsusb` works. |
| Endpoint preferred per **device**, with fallback | The reference table assigns different endpoints to the same protocol (`0x04` for most 884x, `0x02` for `514c:8851`). Keying on protocol alone silently sends reports to the wrong pipe. |
| Protocol reimplemented, not shelled out to | No external binary to trust, audit or ship; one file; and the encoders are checked against two other projects' published byte vectors (`selftest`). |
| Pads zero-pad reports to 64 bytes | Both reference implementations send fixed 64-byte reports. The tool pads identically and compares with trailing zeros stripped, so tests don't produce false mismatches. |
| `active_layer` reorders the write | The `8890` firmware makes the **last written layer** the live one and has no physical selector. Writing layers 1→3 leaves layer 3 live, which is why a naive upload looks like it did nothing. |
| No read-back | The firmware does not expose its configuration to the host over this channel. There is nothing to implement; the config file is the source of truth. |

## 2. Benefits

| Claim | Mechanism that earns it |
|---|---|
| No software running after programming | Settings are written to the pad's own memory; the pad replays them itself. |
| Works on any OS afterwards | Same reason — the host is not involved at run time. |
| No Python dependencies | Everything is stdlib plus the system `libusb-1.0` loaded through `ctypes`. |
| Finds the right pipe on unfamiliar ids | Descriptor walk for class-3/subclass-0/proto-0 interrupt OUT, with the known endpoint preferred and a fallback. |
| Encoders are provably correct | `selftest` replays the byte vectors published by two independent implementations. |
| Safe to run without a device | `validate` and `preview` never open USB; `detect` is read-only. |
| Explains failures instead of a stack trace | Errors name the offending binding ("Layer 2, Key 5: …") and the main loop converts them to one-line messages. |

## 3. Every option

### Commands

| Command | Arguments | Effect | Default |
|---|---|---|---|
| `detect` | – | List connected pads, protocol and the config endpoint it found. Read-only. | – |
| `show-keys` | – | Print valid key names, modifiers, media keys, mouse syntax, LED names. | – |
| `validate` | `FILE` | Parse + encode the config; no device needed. | – |
| `preview` | `FILE` | Encode and print every USB report as hex. | – |
| `upload` | `FILE` | Write the whole profile to the pad. | – |
| `led` | `LAYER MODE [COLOR]` | 884x: set LED mode/colour for a layer. 8890: `led N` raw mode. | colour `red`, layer `0` |
| `layer` | `N` | 8890 only: host layer-select (`03 A1 N`). **Unverified**; prefer `active_layer`. | – |
| `selftest` | – | Replay the reference byte vectors. | – |

### Flags

| Flag | Applies to | Effect |
|---|---|---|
| `--active-layer N` | `upload` | Write layer N last so it becomes the live layer. |
| `--protocol {884x,8890}` | `validate`, `preview`, `upload` | Force a protocol instead of detecting it. |
| `--vendor 0x…`, `--product 0x…` | `upload`, `led`, `layer`, `validate`, `preview` | Target one specific pad when several are attached. |
| `--verbose` | `upload`, `led`, `layer` | Print each report before sending. |
| `--layer N` | `led` | Which 884x layer the LED setting applies to. |

### Config keys

| Key | Values | Default | Effect |
|---|---|---|---|
| `layout` | `15-3` `12-4` `12-3` `12-2` `9-2` `6-1` `4-0` `3-1` `3-0` | inferred from rows/columns/knobs | Declares the physical model; sets key/knob counts. |
| `rows`, `columns`, `knobs` | integers | from `layout` | Explicit geometry override. |
| `orientation` | `normal` `upsidedown` `clockwise` `counterclockwise` | `normal` | Rotates the `buttons` grid to match how you hold the pad. |
| `active_layer` | `1`–`3` | none (last layer wins) | Which layer is live after upload. |
| `layers[].buttons` | grid of action strings or `null` | – | Per-key bindings; `null` leaves the key untouched. |
| `layers[].knobs` | list of `{ccw, press, cw}` | – | Per-knob bindings. |
| `layers[].led.mode` | `off` `backlight` `shock` `shock2` `press` | – | 884x only. |
| `layers[].led.color` | `white` `red` `orange` `yellow` `green` `cyan` `blue` `purple` | – | 884x only. |

## 4. Tested claims

Measured on physical hardware, by pressing keys and reading the resulting evdev
events:

- `1189:8890`, 3 keys, no knob — interface 1 / EP `0x02`:
  keys bound to `ctrl-c` / `ctrl-v` / `ctrl-x` copied, pasted and cut;
  `active_layer: 2` made key 1 emit `d`.
- `514c:8850`, 6 keys + 1 knob — interface 0 / EP `0x04`:
  keys 1–6 emitted `a`–`f` in order; knob counterclockwise → `g`,
  press → `h`, clockwise → `i`, exactly one event per detent.

The other ids in the table are supported on the strength of the descriptor shape
and the reference implementations' device lists. They have **not** been exercised
on hardware here.

`selftest` proves the encoders match the reference projects' byte vectors. It
does not prove a given pad agrees with them.

## 5. Known limits

- **No acknowledgement.** `upload` printing `done` means libusb accepted every
  transfer. The firmware can neither confirm nor report its state.
- **`8890` ceilings:** 12 keys / 3 knobs, 5 steps per macro, no delays, no LED
  control.
- **3-key boards** accept modifiers only on the first step of a sequence.
- **`layer N`** is documented by a third-party project but had no effect on the
  unit tested here; `active_layer` is the working mechanism.
- **Vendor ids are reused.** The same id can carry different firmware dialects;
  `514c:8850` is classified as a third protocol by the reference tool yet the
  tested unit spoke the 884x framing. Probe before trusting a profile.
- **Only the protocols implemented here are covered.** A `0xFD` (ch57x-3) unit
  will not be programmed by this tool.
