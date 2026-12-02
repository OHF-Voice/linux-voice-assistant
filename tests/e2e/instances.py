"""LVA instances of their own for end-to-end tests that need other options, a restart or an empty preferences file."""

import asyncio
import json
import shutil
import subprocess
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Dict, Iterator, List, Optional

from .conftest import LVA_START_TIMEOUT, SETTLE_SECONDS, _free_port, _store_log
from .fake_ha import FakeHomeAssistant
from .lva import REPO_DIR, LvaProcess
from .waiting import wait_until


@contextmanager
def running_lva(work_dir: Path, name: str, extra_args: Optional[List[str]] = None) -> Iterator[LvaProcess]:
    """
    Run an LVA for the duration of the block.
    :param work_dir: Directory of its preferences file.
    :param name: Name of the log file.
    :param extra_args: Options added to the ones of every test instance, a repeated option overrides them.
    """
    process = LvaProcess(_free_port(), _free_port(), work_dir, extra_args=extra_args)
    process.start()
    try:
        assert process.wait_for_log("Server started", LVA_START_TIMEOUT), f"LVA did not start:\n{process.full_log()}"
        yield process
    finally:
        process.stop()
        _store_log(process, f"lva-{name}.log")


def restart(process: LvaProcess) -> None:
    """Stop LVA and start it again with the same options and preferences file."""
    mark = process.log_mark()
    process.stop()
    process.start()
    assert process.wait_for_log("Server started", LVA_START_TIMEOUT, since=mark), process.log_since(mark)


def run_until_exit(work_dir: Path, extra_args: List[str]) -> "subprocess.CompletedProcess[str]":
    """Start an LVA that is expected to stop on its own and return its exit code and log."""
    process = LvaProcess(_free_port(), _free_port(), work_dir, extra_args=extra_args)
    command = process._command  # pylint: disable=protected-access
    return subprocess.run(command, cwd=REPO_DIR, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=LVA_START_TIMEOUT, check=False)


@asynccontextmanager
async def home_assistant_of(process: LvaProcess, settle: bool = True) -> AsyncIterator[FakeHomeAssistant]:
    """
    Connect a fake Home Assistant for the duration of the block.
    :param process: The LVA to connect to.
    :param settle: Wait before the test speaks, like the ``ha`` fixture.
    """
    ha = FakeHomeAssistant()
    await ha.connect(process.api_port)
    try:
        if settle:
            await asyncio.sleep(SETTLE_SECONDS)
        yield ha
    finally:
        await ha.disconnect()


def read_preferences(work_dir: Path) -> Dict[str, Any]:
    """The stored preferences, empty while LVA is still writing the file."""
    try:
        preferences: Dict[str, Any] = json.loads((work_dir / "preferences.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return preferences


async def wait_for_preference(work_dir: Path, name: str, value: Any) -> None:
    await wait_until(lambda: read_preferences(work_dir).get(name) == value, 10.0, f"preference {name} = {value!r}")


def copy_wake_words(target: Path) -> Path:
    """A wake word root with a copy of the internal wake words, so a test can add or download wake words."""
    shutil.copytree(REPO_DIR / "wakewords" / "internal", target / "internal")
    return target
