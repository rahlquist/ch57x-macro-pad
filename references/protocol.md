# CH57x configuration protocol — byte reference

Depth for debugging a binding or adding a chip family. `scripts/ch57x.py`
encodes all of this; this file is for reading, not re-implementing.

## Transport

- USB composite device, one configuration.
- Config interface: `bInterfaceClass = 0x03` (HID), subclass `0x00`, protocol
  `0x00`, with exactly one **interrupt OUT** endpoint.
  - `884x` family: endpoint address `0x04`
  - `8890`: endpoint address `0x02` (interface 1)
- Reports are 64 bytes, written to that endpoint, ~4 ms apart.
- The 8890's config interface has **no hidraw node**; a 4-interface pad exposes
  only 3 `/dev/hidraw*` nodes. hidapi/hidraw cannot reach it — use libusb.

## Dialects — the product id alone does not pick the protocol

Four dialects exist and the split does not follow vendor/product id alone:

| Dialect | Devices | Write command |
|---|---|---|
| ch57x-1 | `1189:8840`, `1189:8842`, `1189:8850`, `514c:8851` | `0xFE` |
| ch57x-2 | `1189:8890` | per-key framing (below) |
| ch57x-3 | `514c:8850` on units that do not answer `0xFB` | `0xFD` |
| lctech | `1189:8890` reporting as **"LCKEY"** (3-key pad with LCD) | one report per binding |

`514c:8850` is therefore at least two different keypads, and `1189:8890` is not
one keypad either — for that id the product name decides. Sending one dialect's
messages to another is **accepted without error and does nothing useful**, which
is how a save can look successful while no key works. Detect the dialect and
refuse rather than write hopefully.

### `0xFC` geometry declaration — hazard

`03 FC <a> <b>` declares the hardware geometry (keys, knobs). The firmware
recognises fifteen pairs only: `(0,0) (2,0) (3,1) (4,0) (4,1) (5,0) (6,0)
(6,1) (6,2) (9,2) (9,3) (11,3) (12,2) (12,3) (15,3)` — note there is **no
`(3, 0)`**. Sending the wrong pair makes the firmware drive only that many keys,
which looks exactly like broken hardware; bindings survive, only the declared
geometry changes. Never send it unless deliberately re-declaring, and never
bare (pause, rewrite the LED record, then commit).

## Report framing

Every message is 64 bytes, zero-padded, and starts with report id `0x03`.

### 884x — bind an action

```
03 FE <id> <layer 1..3> <kind> 00 00 00 00 00 <payload…>
```

`kind`: `01` keyboard, `02` media, `03` mouse.

Commit after **every** binding (three messages):

```
03 AA AA
03 FD FE FF
03 AA AA
```

Optional delay, sent right after the binding message and before the commit:

```
03 FE <id> <layer> 05 <delay_lo> <delay_hi>     ; ms, little-endian, max 6000
```

### 8890 — bind an action

```
03 FE <layer> 01 01                        ; start binding
03 <id> <tag> …                            ; one or more payload messages
03 AA AA                                   ; finish binding
```

`tag = (layer << 4) | kind`, layer 1–3, kind as above. No commit triple, no
per-binding delay.

## Target IDs

| Control | 884x ID | 8890 ID |
|---|---|---|
| Key *n* (0-based) | `n + 1` (keys 0–14) | `n + 1` (keys 0–11) |
| Knob *k* turn left (CCW) | `16 + 3k` | `13 + 3k` |
| Knob *k* press | `17 + 3k` | `14 + 3k` |
| Knob *k* turn right (CW) | `18 + 3k` | `15 + 3k` |

On 884x 12-key + 4-knob models the 4th knob uses IDs `13/14/15` (the IDs of
keys 13–15, which those boards lack) — that is why 4 knobs require ≤ 12 keys.

Keys are numbered left-to-right, top-to-bottom; knob 1 is the large knob.

## Action payloads

### Keyboard (`kind 01`) — 884x

```
03 FE <id> <layer> 01 00 00 00 00 00 <count> [<mods> <keycode>] × count
```

- `keycode`: USB HID keyboard usage, page `0x07` (`A = 0x04`, `Enter = 0x28`,
  `F1 = 0x3A`, `→ = 0x4F`).
- `mods` bitmask: `0x01` LCtrl, `0x02` LShift, `0x04` LAlt, `0x08` LWin,
  `0x10` RCtrl, `0x20` RShift, `0x40` RAlt, `0x80` RWin.
- A lone modifier chord uses `count = 0` so it combines with other keys.
- Max 18 chords (884x), 5 (8890).

### Keyboard — 8890

```
03 <id> <tag> <n> <i> <mods> <keycode>
```

Sent for the empty chord first (`i = 0`, mods/keycode 0), then for each real
chord `i = 1..n`. The firmware expects that leading empty chord.

### Media (`kind 02`)

```
884x: 03 FE <id> <layer> 02 00 00 00 00 00 00 <usage_lo> <usage_hi>
8890: 03 <id> <tag> <usage_lo> <usage_hi>
```

16-bit HID consumer usage, page `0x0C`: volume up/down `0xE9`/`0xEA`, mute
`0xE2`, play/pause `0xCD`, next/prev `0xB5`/`0xB6`, stop `0xB7`, brightness
`0x6F`/`0x70`, calculator `0x192`, browser home/back/forward `0x223`/`0x224`/`0x225`.

### Mouse (`kind 03`)

```
884x click : 03 FE <id> <layer> 03 00 00 00 00 00 01 <mods> <buttons>
884x wheel : 03 FE <id> <layer> 03 00 00 00 00 00 03 <mods> 00 00 00 <delta:int8>
884x move : 03 FE <id> <layer> 03 00 00 00 00 00 05 <mods> 00 <dx:int8> <dy:int8>
884x drag : 03 FE <id> <layer> 03 00 00 00 00 00 05 <mods> <buttons> <dx> <dy>

8890 click : 03 <id> <tag> <buttons> 00 00 00 <mods>
8890 wheel : 03 <id> <tag> 00 00 00 <delta:int8> <mods>
8890 move : 03 <id> <tag> 00 <dx> <dy> 00 <mods>
8890 drag : 03 <id> <tag> <buttons> <dx> <dy> 00 <mods>
```

`buttons`: left `0x01`, right `0x02`, middle `0x04`.
`mods` (mouse): ctrl `0x01`, shift `0x02`, alt `0x04`.

## LED

884x, per layer:

```
03 FE B0 <layer> 08 00 00 00 00 00 01 00 <code>
03 FD FE FF
```

`code = (color << 4) | mode`; mode: off `0`, backlight `1`, shock `2`, shock2
`3`, press `4`, backlight-white `5`; color: white `0`, red `1`, orange `2`,
yellow `3`, green `4`, cyan `5`, blue `6`, purple `7`.

8890 (raw mode number only, no colour/mode split):

```
03 A1 01
03 B0 18 <mode>
03 AA A1
```

## Layouts and limits

| Layout | Keys | Knobs | 884x | 8890 |
|---|---|---|---|---|
| `15-3` | 15 | 3 | yes | no |
| `12-4` | 12 | 4 | yes | no |
| `12-3` | 12 | 3 | yes | yes |
| `12-2` | 12 | 2 | yes | yes |
| `9-2` | 9 | 2 | yes | yes |
| `6-1` | 6 | 1 | yes | yes |
| `4-0` | 4 | 0 | yes | yes |
| `3-1` | 3 | 1 | yes | yes |
| `3-0` | 3 | 0 | yes | yes |

- 884x: max 18 chords, delays supported, LEDs, up to 15 keys / 4 knobs.
- 8890: max 12 keys / 3 knobs, 5 chords, no delays, no LED control.
- One-row boards with at most 3 keys (`3-1`, `3-0`) accept modifiers only on the
  **first** chord of a sequence.

## Verification

`python3 scripts/ch57x.py selftest` replays the published byte vectors from
both reference implementations. Compare with trailing zeros stripped — both
sides zero-pad to 64 bytes.

There is **no ACK**: the pad never confirms a write, so `upload` printing `done`
only means libusb accepted every 64-byte transfer. The only real check is a key
press against the pad's evdev events.

Read-back is **unverified, not impossible**. The tested 8890 never answered a
read, but a third-party protocol note documents `0xFA` returning the key
configuration over HID on the 884x family. Do not state "the firmware cannot
report its configuration" as fact — scope the claim to the chip you tested.

## Live layer (which layer is active)

Two mechanisms exist, and they are not the same:

- **884x (ch57x-1)** — a physical switch on the case picks the layer. The host
  cannot change it.
- **8890 (ch57x-2)** — *no physical switch*. The firmware makes the **last layer
  written** live. A plain `upload` writes layers 1→3, so the pad ends up on
  layer 3.

`active_layer: N` in the config (or `upload --active-layer N`) reorders the
write so layer N goes last, which makes it live.

Verified on a 3-key `1189:8890`: with layers `a b c` / `d e f` / `g h i`, a
plain upload left the pad on layer 3 (key 1 → `g`); `active_layer: 2` made
key 1 → `d`.

`03 A1 <layer>` ("select the active layer") is documented for ch57x-2 by a
third-party implementation, but had **no effect** on that same unit — the
command was accepted and the layer did not change. Treat it as unverified.

## Adding a device id

1. `lsusb -d <vid>:<pid>` — confirm it is present and composite.
2. `lsusb -v -d <vid>:<pid>` — find the interface with `bInterfaceClass 3`,
   `bInterfaceSubClass 0`, `bInterfaceProtocol 0`, and read its **interrupt OUT**
   endpoint address. That address is the config pipe.
3. Register `(vid, pid, protocol)` in `DEVICES`; add the protocol to
   `PREFERRED_ENDPOINT` if its endpoint is new. `detect` must then print
   `interface N, EP 0xNN OUT` for it.
4. Prove the dialect before trusting a profile: upload a single-layer config
   where every key emits a different letter (`a b c` / `d e f` …), press each
   key, and read the emitted codes from evdev. Distinct letters confirm the
   framing and the key numbering at once.
5. If the `0xFE` (ch57x-1) framing produces nothing, try the `0xFD` (ch57x-3)
   framing before calling the device unsupported — the same id is used for both.

Do not mark a new id "supported" on the strength of `upload` exiting 0; the
firmware never ACKs. Confirmation is a key press.

## Verified on hardware

**`1189:8890`, 3 keys, no knob** — interface 1 / EP `0x02` OUT.
- `active_layer: 1` → key 1 `ctrl-c` copied, key 2 `ctrl-v` pasted,
  key 3 `ctrl-x` cut.
- `active_layer: 2` made key 1 emit `d`; a plain upload left it on layer 3.

**`514c:8850`, 6 keys + 1 knob** — interface 0 / EP `0x04` OUT, 884x framing.
- Keys 1–6 → `a b c d e f` in order.
- Knob counterclockwise → `g`, press → `h`, clockwise → `i`; exactly one event
  per detent, and the CCW/CW labels match the physical rotation.
- This id is absent from both reference implementations' device tables; it was
  added here on the strength of the USB shape (class 3 / subclass 0 / proto 0,
  interrupt OUT `0x04`, 64-byte) and confirmed by read-back-free key testing.

- Note: `keyd` / `input-remapper` `EVIOCGRAB` the pad's evdev nodes; read the
  daemon's virtual keyboard (check `/proc/bus/input/devices`) when verifying.
- The `514c:8850` pad has a physical **LAYER** button and a wired/wireless
  switch. Only the selected layer's bindings fire, so a freshly uploaded
  profile looks dead until the right layer is selected. Programming requires
  the USB cable; the manual states wireless links cannot be programmed and the
  pad sleeps after ~3 minutes idle.
- Other units carrying the `514c:8850` id may be the `0xFD` (ch57x-3) variant —
  probe one distinctive letter per key before uploading a real profile.
