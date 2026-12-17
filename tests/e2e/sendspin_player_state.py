"""A fake Sendspin player whose state, volume and mute a test can change, and that follows the commands of LVA."""

# pylint: disable=duplicate-code

from pathlib import Path

from .fake_sendspin import FakeSendspinPlayer


class ControllableSendspinPlayer(FakeSendspinPlayer):
    """Starts stopped. ``play``, ``pause`` and ``stop`` change its state like the real player."""

    def __init__(self, directory: Path, volume: int = 80) -> None:
        super().__init__(directory, volume)
        self.state = "stopped"
        self.muted = False

    def _serve(self) -> None:
        while True:
            try:
                connection, _ = self._server.accept()
            except OSError:
                return
            with connection:
                request = connection.makefile().readline().strip()
                with self._lock:
                    self._requests.append(request)
                    if request.startswith("vol "):
                        self.volume = int(request.split()[1])
                    elif request.startswith("mute "):
                        self.muted = request.split()[1] == "on"
                    elif request in ("play", "pause", "stop"):
                        self.state = {"play": "playing", "pause": "paused", "stop": "stopped"}[request]
                    reply = "ok\n"
                    if request == "status-kv":
                        reply += f"version=1\nstate={self.state}\ngroup_volume={self.volume}\ngroup_muted={int(self.muted)}\n"
                connection.sendall(reply.encode())
