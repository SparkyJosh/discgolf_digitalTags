# Disc Golf Digital Tags (v1)

Digital disc golf **tags** over [MeshCore](https://github.com/meshcore-dev/MeshCore) LoRa radios.

A tag league works like this: every player holds a numbered tag, and the number is their rank. Beat
the holder of a lower tag in person and you take their number. This project puts that tag on a
MeshCore radio's screen, keeps it up to date over the mesh, and lets players claim and confirm
challenges from the radio itself. No phone signal or internet is needed at the course.

It runs in Visalia, California, on the local mesh, with
[visaliadiscgolf.com](https://visaliadiscgolf.com) as the league website.

**Flash a radio from your browser:** https://sparkyjosh.github.io/discgolf_digitalTags/

## What the radio shows

The firmware is the normal MeshCore Bluetooth companion (it still works with the MeshCore app), plus
a **tag page**:

- your tag number, large
- your place on each course layout this month (e.g. `Plaza L 3/11`)
- the next league event
- the 6-digit code for linking a new radio
- challenge prompts: "Joe claims #7": hold the button for YES, double-click for NO

Page 1 is the Bluetooth pairing PIN, page 2 is the tag page. Click the button to change page; hold
it on the tag page to refresh (or to send `DG HELLO` on a radio that is not linked yet). While a
challenge prompt is showing, hold = YES and double-click = NO; the prompt stays up ("Sending YES...")
until the league answers.

## Supported radios

| Radio | PlatformIO env | Status |
| --- | --- | --- |
| Heltec WiFi LoRa 32 V2 | `Heltec_v2_tag_radio_ble` | Tested |
| Heltec WiFi LoRa 32 V3 | `Heltec_v3_tag_radio_ble` | Tested |
| Heltec WiFi LoRa 32 V4 (OLED version) | `heltec_v4_tag_radio_ble` | Tested |
| Heltec Wireless Tracker V1.1 | `Heltec_Wireless_Tracker_tag_radio_ble` | Tested |
| Heltec Wireless Tracker V2 | `heltec_tracker_v2_tag_radio_ble` | Builds, **not tested yet** |
| RAK WisBlock RAK4631 (with optional SSD1306 OLED) | `RAK_4631_tag_radio_ble` | Builds, **not tested yet** |
| LilyGO T-Echo | `LilyGo_T-Echo_tag_radio_ble` | Builds, **not tested yet** |
| Raspberry Pi Pico W + Waveshare Pico-LoRa-SX1262 hat (no screen) | `PicoW_Waveshare_tag_radio` | Tested |

> **RAK4631 and T-Echo builds have not been tested on hardware yet.** They are built from the same
> code as the tested Heltec radios, but the screens, buttons and flashing differ. Keep a copy of your
> current firmware, and please open an issue with what you find.

## Download a ready-made file (no building needed)

Every [release](https://github.com/SparkyJosh/discgolf_digitalTags/releases/latest) has one file per radio,
built by GitHub Actions from the patch in this repo:

| Radio | Full install | Update (keeps contacts) |
| --- | --- | --- |
| Heltec V2 | [heltec-v2-merged.bin](https://github.com/SparkyJosh/discgolf_digitalTags/releases/latest/download/discgolf-tags-heltec-v2-merged.bin) | [heltec-v2.bin](https://github.com/SparkyJosh/discgolf_digitalTags/releases/latest/download/discgolf-tags-heltec-v2.bin) |
| Heltec V3 | [heltec-v3-merged.bin](https://github.com/SparkyJosh/discgolf_digitalTags/releases/latest/download/discgolf-tags-heltec-v3-merged.bin) | [heltec-v3.bin](https://github.com/SparkyJosh/discgolf_digitalTags/releases/latest/download/discgolf-tags-heltec-v3.bin) |
| Heltec V4 | [heltec-v4-merged.bin](https://github.com/SparkyJosh/discgolf_digitalTags/releases/latest/download/discgolf-tags-heltec-v4-merged.bin) | [heltec-v4.bin](https://github.com/SparkyJosh/discgolf_digitalTags/releases/latest/download/discgolf-tags-heltec-v4.bin) |
| Heltec Wireless Tracker V1.1 | [heltec-tracker-v1.1-merged.bin](https://github.com/SparkyJosh/discgolf_digitalTags/releases/latest/download/discgolf-tags-heltec-tracker-v1.1-merged.bin) | [heltec-tracker-v1.1.bin](https://github.com/SparkyJosh/discgolf_digitalTags/releases/latest/download/discgolf-tags-heltec-tracker-v1.1.bin) |
| Pico W + Waveshare hat | [pico-w-waveshare.uf2](https://github.com/SparkyJosh/discgolf_digitalTags/releases/latest/download/discgolf-tags-pico-w-waveshare.uf2) | same file |
| RAK4631 (not tested yet) | [rak4631.uf2](https://github.com/SparkyJosh/discgolf_digitalTags/releases/latest/download/discgolf-tags-rak4631.uf2) | same file |
| LilyGO T-Echo (not tested yet) | [t-echo.uf2](https://github.com/SparkyJosh/discgolf_digitalTags/releases/latest/download/discgolf-tags-t-echo.uf2) | same file |

- **ESP32 radios:** the easiest route is this project's [web flasher](https://sparkyjosh.github.io/discgolf_digitalTags/)
  (no download at all). With any other ESP32 flashing tool (for example `esptool`), write the
  `-merged.bin` at address `0x0` for a full install, or the update `.bin` at `0x10000`.
- **RAK4631, T-Echo, Pico W:** double-tap reset (on a Pico W, hold BOOTSEL while plugging in) so the radio
  shows up as a USB drive, then copy the `.uf2` onto it. This keeps the radio's identity and contacts.
  nRF52 releases also include a `-dfu.zip` for flashers that use serial DFU.

A fresh install starts with the league channel **`#visaliadiscgolf`** instead of the usual **Public**
channel, so new players aren't scrolling through Public traffic. Radios that already have saved
channels keep them. Players can still add Public in the MeshCore app.

Builds use the US mesh preset used around Visalia: **910.525 MHz, BW 62.5 kHz, SF 7**, Bluetooth
PIN `123456`. Change `LORA_FREQ`, `LORA_BW`, `LORA_SF`, `TAG_LISTENER_KEY` and `TAG_DEFAULT_CHANNEL_*` in the patch to
run your own league.

## How it fits together

```
 tag radio  --DM-->  league listener (MeshCore companion on a Raspberry Pi)  -->  league database + website
            <--DM--
 everyone   --#visaliadiscgolf channel-->  scores and chat
```

- The **listener** is a MeshCore companion radio connected to a Pi running the league software
  (`server/`). Tag radios talk to it with short direct messages; see [PROTOCOL.md](PROTOCOL.md).
- Every message waits for a MeshCore ACK, with retries, so missed updates catch up at the next
  check-in.
- A radio speaks for a player only through its **public key**, never its display name. New radios are
  linked with a one-time code and then **approved by an organizer**; nothing is automatic.
- Tag changes from challenges are confirmed by **both** players' radios, or by an organizer.
- Players who miss a set number of events can be moved down; an organizer reviews each drop.

## Joining (players)

1. Flash a supported radio from the [web flasher](https://sparkyjosh.github.io/discgolf_digitalTags/),
   or drop it off with an organizer to be flashed.
2. Pair it in the MeshCore app and join the hashtag channel `#visaliadiscgolf`.
3. On the tag page, hold the button. The radio receives a 6-digit code.
4. Enter the code and your name at [visaliadiscgolf.com/start](https://visaliadiscgolf.com/start).
   Once an organizer approves it, your tag appears.

Screenless tag radios (the Pico W build) do the same check-ins; the code and numbers show up as
messages from DiscGolfListener in the MeshCore app.

**No tag firmware, or a radio without a screen?** Use the stock MeshCore app: send an advert, then
DM **DiscGolfListener** the text `DG HELLO`. The code comes back as a DM in the app. Typing `/start`
in `#visaliadiscgolf` gets these instructions as a channel reply (the code itself is only ever sent
by DM).

Flashing over an existing MeshCore install keeps the radio's name, keys and contacts as long as you
**don't erase** the device.

## Building the firmware

Only needed to change the firmware; the ready-made files above cover the supported radios.
Needs git, python3 and [PlatformIO](https://platformio.org/).

```bash
./firmware/build.sh                          # all supported boards
./firmware/build.sh Heltec_v2_tag_radio_ble  # one board
```

The script clones MeshCore at the tested commit (`75b04ef`), applies
`firmware/meshcore-tag-radio.patch` and builds. PlatformIO's files land in `build/<env>/`, and the
single ready-to-flash files (the same ones attached to releases) in `build/release/`. ESP32 builds are
combined into one `-merged.bin` by `firmware/merge_bin.py` (standard library only). To flash over USB
from that MeshCore checkout:

```bash
cd build/MeshCore && pio run -e Heltec_v2_tag_radio_ble -t upload
```

GitHub Actions builds every push; pushing a version tag (`git tag v1.4.0 && git push --tags`)
publishes a release with the ready-to-flash files attached.

## Repository layout

| Path | What |
| --- | --- |
| `firmware/meshcore-tag-radio.patch` | Patch on MeshCore: `TagRadio.h` (new), tag page in `ui-new/UITask.cpp`, board envs |
| `firmware/build.sh` | Clone, patch, build, and make the ready-to-flash files |
| `firmware/merge_bin.py`, `firmware/boot_app0.bin` | Combine an ESP32 build into one file flashed at `0x0` |
| `docs/` | Web flasher (GitHub Pages) and the binaries it serves |
| `server/` | League side: tags, layouts, events, radio messaging and admin/public pages (Python); tests: `python3 server/tests/run_tests.py` |
| `PROTOCOL.md` | The radio message format |

## Credits

Written by [SparkyJosh](https://github.com/SparkyJosh) with help from Claude, Anthropic's AI
assistant, which wrote much of the code alongside him. Built on
[MeshCore](https://github.com/meshcore-dev/MeshCore).

MIT licensed; see [LICENSE](LICENSE).
