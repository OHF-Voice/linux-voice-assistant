---
name: "🐛 Report a bug"
about: Something does not work as described in docs/behavior.md
labels: bug
---

## Type of issue

<!--
Tick exactly one box. CI sets the label from the ticked box.
-->

- [x] Bug (something does not work as described) — `bug`
- [ ] New feature, submitted with a pull request — `new-feature`
- [ ] Enhancement to an existing feature, submitted with a pull request — `enhancement`

## What happened?

<!--
A few sentences. What did you expect, what happened instead?
`docs/behavior.md` describes what LVA is supposed to do.
-->

## Steps to reproduce

1.
2.

## Setup

- LVA version: <!-- the "Version:" line at the top of the log -->
- Installation: <!-- Docker Compose, systemd, PiCompose, other -->
- Home Assistant version:
- Hardware and operating system:
- Audio server: <!-- PipeWire or PulseAudio, and the audio devices LVA uses -->
- Peripheral (HAT, LED, button), if any:
- Wake word(s) in use:

## Logs

<!--
Start LVA with debug output (`--debug`, or `ENABLE_DEBUG="1"` in the `.env` of the Docker setup),
reproduce the problem and paste the log from the start of LVA (it contains the version and the audio devices).
With Docker Compose: `docker compose logs`.
Please do not paste unreviewed AI output, see the AI policy.
-->

```text

```
