#!/usr/bin/env bash
# Smoke test of docker-compose.yml: starts LVA with Docker Compose the way a user does, with a private PulseAudio server
# as the sound server, and checks that it comes up.
#
# 1. Validates docker-compose.yml and docker-compose.dev.yml (docker compose config).
# 2. Starts a private PulseAudio server with a virtual speaker and microphone (null sinks, like the end-to-end tests).
# 3. Writes an env file from .env.example with the paths of that server and the user running the test.
# 4. Starts docker-compose.yml and waits until fix-permissions has finished, LVA records from the sound server,
#    listens on its ESPHome port and answers an ESPHome Hello. LVA must not restart or exit in that time.
#    With COMPOSE_TEST_EXPECT_LOG it also checks that the log of LVA contains that text.
# 5. Saves the Compose log and removes the containers, volumes and the PulseAudio server again.
#
# Usage: LVA_IMAGE=<image> LVA_IMAGE_TAG=<tag> .github/scripts/compose_smoke_test.sh
# Optional: COMPOSE_TEST_FILE (Compose file to start, default docker-compose.yml of the checkout; for example the one of an
#           older release, to check that it still works with the image),
#           COMPOSE_TEST_EXPECT_LOG (text the log of LVA must contain, for example the compose version line),
#           COMPOSE_TEST_LOG_DIR (where lva.log is written, default a temporary directory),
#           COMPOSE_TEST_PORT / COMPOSE_TEST_PERIPHERAL_PORT (default 6053 / 6055, change them when an LVA already runs),
#           COMPOSE_TEST_TIMEOUT (seconds to wait for the start, default 120).
# Needs docker with the compose plugin, pulseaudio, pactl, ss and python3 on the host.

set -euo pipefail

: "${LVA_IMAGE:?Set LVA_IMAGE to the image to test}"
: "${LVA_IMAGE_TAG:?Set LVA_IMAGE_TAG to the tag to test}"

REPO_DIR=$(cd "$(dirname "$0")/../.." && pwd)
WORK_DIR=$(mktemp -d)
LOG_DIR=${COMPOSE_TEST_LOG_DIR:-$WORK_DIR/logs}
PORT=${COMPOSE_TEST_PORT:-6053}
PERIPHERAL_PORT=${COMPOSE_TEST_PERIPHERAL_PORT:-6055}
TIMEOUT=${COMPOSE_TEST_TIMEOUT:-120}
COMPOSE_FILE=${COMPOSE_TEST_FILE:-$REPO_DIR/docker-compose.yml}
EXPECT_LOG=${COMPOSE_TEST_EXPECT_LOG:-}
PROJECT=lva-compose-test
PULSE_DIR=$WORK_DIR/xdg
ENV_FILE=$WORK_DIR/lva.env
export ENV_FILE

compose() {
  docker compose -f "$COMPOSE_FILE" -p "$PROJECT" --env-file "$ENV_FILE" "$@"
}

cleanup() {
  mkdir -p "$LOG_DIR"
  compose logs --no-color --timestamps > "$LOG_DIR/lva.log" 2>&1 || true
  compose down --volumes --remove-orphans > /dev/null 2>&1 || true
  XDG_RUNTIME_DIR=$PULSE_DIR pulseaudio --kill > /dev/null 2>&1 || true
  echo "Compose log: $LOG_DIR/lva.log"
  case "$LOG_DIR" in
    "$WORK_DIR"/*) ;;
    *) rm -rf "$WORK_DIR" ;;
  esac
}
trap cleanup EXIT

fail() {
  echo "::error::$1"
  echo "----- Compose log -----"
  compose logs --no-color --tail=200 || true
  exit 1
}

### Sound server
mkdir -p "$PULSE_DIR" && chmod 700 "$PULSE_DIR"
# Without the session bus, so that it also starts on a desktop where the user's sound server holds the D-Bus name.
XDG_RUNTIME_DIR=$PULSE_DIR env -u DBUS_SESSION_BUS_ADDRESS pulseaudio -n --daemonize=yes --exit-idle-time=-1 \
  --load=module-native-protocol-unix \
  --load="module-null-sink sink_name=lva_speaker" \
  --load="module-null-sink sink_name=lva_mic" \
  --load="module-remap-source master=lva_mic.monitor source_name=lva_mic_source"
# LVA's audio library hides monitor sources, so the microphone is a remapped copy of the monitor.
XDG_RUNTIME_DIR=$PULSE_DIR pactl set-default-sink lva_speaker
XDG_RUNTIME_DIR=$PULSE_DIR pactl set-default-source lva_mic_source

### Env file: .env.example with the values of this host
cp "$REPO_DIR/.env.example" "$ENV_FILE"
cat >> "$ENV_FILE" << EOF

### Compose smoke test
LVA_IMAGE="$LVA_IMAGE"
LVA_IMAGE_TAG="$LVA_IMAGE_TAG"
LVA_USER_ID="$(id -u)"
LVA_USER_GROUP="$(id -g)"
LVA_XDG_RUNTIME_DIR="$PULSE_DIR"
LVA_PULSE_SERVER="$PULSE_DIR/pulse/native"
LVA_PULSE_COOKIE="$PULSE_DIR/pulse/cookie"
CLIENT_NAME="lva-compose-test"
PORT="$PORT"
PERIPHERAL_PORT="$PERIPHERAL_PORT"
ENABLE_ZEROCONF="0"
ENABLE_DEBUG="1"
EOF

### Validate the Compose files
for file in docker-compose.yml docker-compose.dev.yml; do
  echo "Validating $file"
  docker compose -f "$REPO_DIR/$file" -p "$PROJECT" --env-file "$ENV_FILE" config --quiet || fail "$file is not a valid Compose file"
done

### Start
compose up --detach --quiet-pull || fail "docker compose up failed"
container=$(compose ps --quiet linux-voice-assistant)
[ -n "$container" ] || fail "The linux-voice-assistant container was not created"

recording=0
listening=0
hello=0
address=""
deadline=$((SECONDS + TIMEOUT))
while [ $SECONDS -lt $deadline ]; do
  read -r status restarts < <(docker inspect --format '{{.State.Status}} {{.RestartCount}}' "$container")
  if [ "$status" != "running" ] || [ "$restarts" != "0" ]; then
    fail "LVA stopped or restarted (status $status, $restarts restarts)"
  fi

  if [ $recording -eq 0 ] && [ -n "$(XDG_RUNTIME_DIR=$PULSE_DIR pactl list short source-outputs)" ]; then
    echo "LVA records from the sound server"
    recording=1
  fi

  if [ $listening -eq 0 ]; then
    address=$(ss -ltnH "sport = :$PORT" | awk 'NR == 1 {print $4}')
    if [ -n "$address" ]; then
      echo "LVA listens on $address"
      listening=1
    fi
  fi

  if [ $listening -eq 1 ] && [ $hello -eq 0 ]; then
    if python3 - "$address" << 'EOF'; then
import socket
import sys

host, port = sys.argv[1].rsplit(":", 1)
host = host.strip("[]")
if host in ("0.0.0.0", "*", "::"):
    host = "127.0.0.1"
with socket.create_connection((host, int(port)), timeout=5) as sock:
    # Plaintext ESPHome frame: preamble 0x00, length 0, message type 1 (HelloRequest)
    sock.sendall(b"\x00\x00\x01")
    answer = sock.recv(3)
# Preamble 0x00, length, message type 2 (HelloResponse)
sys.exit(0 if len(answer) == 3 and answer[0] == 0 and answer[2] == 2 else 1)
EOF
      echo "LVA answers an ESPHome Hello"
      hello=1
    fi
  fi

  if [ $recording -eq 1 ] && [ $hello -eq 1 ]; then
    break
  fi
  sleep 2
done

[ $recording -eq 1 ] || fail "LVA did not record from the sound server within $TIMEOUT s"
[ $listening -eq 1 ] || fail "LVA did not listen on port $PORT within $TIMEOUT s"
[ $hello -eq 1 ] || fail "LVA did not answer an ESPHome Hello within $TIMEOUT s"

if [ -n "$EXPECT_LOG" ]; then
  lva_log=$(compose logs --no-color linux-voice-assistant)
  grep -qF -- "$EXPECT_LOG" <<< "$lva_log" || fail "The log of LVA does not contain: $EXPECT_LOG"
  echo "The log of LVA contains: $EXPECT_LOG"
fi

fix_permissions_exit=$(docker inspect --format '{{.State.ExitCode}}' "$(compose ps --all --quiet fix-permissions)")
[ "$fix_permissions_exit" = "0" ] || fail "fix-permissions exited with code $fix_permissions_exit"

echo "Compose smoke test passed"
