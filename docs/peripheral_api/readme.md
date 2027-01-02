# Peripheral WebSocket API

Linux Voice Assistant exposes a WebSocket API on port 6055 that lets external scripts and containers integrate with LVA in real time: LED rings, button boards, displays and other peripherals.

The API is versioned, so a peripheral written for an older version keeps working when a newer one appears. A peripheral chooses the version with the path of the URL:

| URL | Version | Specification |
|-----|---------|---------------|
| `ws://<lva-host>:6055/v1` | 1 | [Version 1](v1.md) |
| `ws://<lva-host>:6055/v2` | 2 | [Version 2](v2.md), the reduced API of the Linux Peripherals Controller |
| `ws://<lva-host>:6055/` (no path) | 1 | Peripherals written before versioning connect like this and keep working. |

- Clients of different versions can be connected at the same time. Each one only sees the events and commands of its own version.
- A path that is not a supported version is refused with HTTP 404, and LVA logs the versions it supports.
- Each version is its own module (the folders `linux_voice_assistant/peripheral_api/v1/` and `v2/`) with its own specification page. A change to one version never changes another. Version 1 is only changed to fix bugs.
- An unknown version is refused, a version is only removed as a breaking change. What LVA does for a peripheral is described in the specification of each version, the rest of LVA in [behavior.md](../behavior.md).

The port and the address are set with `--peripheral-host` and `--peripheral-port`. `--disable-peripheral-api` turns the API off.

In the experimental [Voice Incubator mode](../behavior.md#voice-incubator-mode-experimental) (`--enable-incubator 1`) the API listens on `--incubator-peripheral-port` (default `6060`) and `--peripheral-port` is not used, because `6055` belongs to the satellite of the Voice Incubator app there. All versions keep working: LED light, button press sensor and button lock that a peripheral registers appear on the Home Assistant device page, the button and mute commands work, and `lva_status` describes the app instead of Home Assistant (`connected` while an app is connected). There is no Assist satellite, so what belongs to the voice pipeline (for example `stt_text` and the wake word reports) comes from the app through LVA.

**No authentication, only reachable from this machine by default.** All versions accept every client without authentication. LVA binds the API to `127.0.0.1` by default, so only peripherals on the same machine can connect (containers with `network_mode: host` included). If a peripheral runs on another device or in a container with its own network, start LVA with `--peripheral-host 0.0.0.0`. Then any device on the same network can connect, and anyone on the LAN can mute or unmute the microphone, start a voice pipeline (which sends captured audio to the configured conversation agent), change the volume, or register entities in Home Assistant. LVA logs a warning at startup whenever the API is bound to an address other than `127.0.0.1`, `::1` or `localhost`.
