"""Tests for the startup check of the directories and files LVA needs."""

import errno
import logging
import os
from pathlib import Path
from typing import List, Optional

import pytest

from linux_voice_assistant.startup_paths import PathError, PathOwner, PathProblem, RequiredPath, check_paths, describe_path_error, log_path_errors, required_paths

_needs_non_root = pytest.mark.skipif(os.geteuid() == 0, reason="root can read and write regardless of the permission bits")


def _required(tmp_path: Path, encryption_enabled: bool = False, encryption_key_path: Optional[Path] = None) -> List[RequiredPath]:
    return required_paths(
        preferences_path=tmp_path / "configuration" / "preferences.json",
        encryption_enabled=encryption_enabled,
        encryption_key_path=encryption_key_path or tmp_path / "configuration" / "encryption.key",
    )


def _error(problem: PathProblem, required: RequiredPath, error_number=errno.EACCES, reason="Permission denied") -> PathError:
    return PathError(required=required, problem=problem, reason=reason, error_number=error_number, owner=PathOwner(path=Path("/app"), user_id=0, group_id=0, mode=0o755))


# required_paths


def test_required_paths_missing_preferences_need_a_writable_directory(tmp_path: Path) -> None:
    assert _required(tmp_path) == [RequiredPath(path=tmp_path / "configuration", is_directory=True, writable=True)]


def test_required_paths_existing_preferences_must_be_readable_and_writable(tmp_path: Path) -> None:
    preferences_path = tmp_path / "configuration" / "preferences.json"
    preferences_path.parent.mkdir()
    preferences_path.write_text("{}", encoding="utf-8")

    assert _required(tmp_path) == [RequiredPath(path=preferences_path, is_directory=False, writable=True)]


def test_required_paths_existing_encryption_key_must_be_readable_only(tmp_path: Path) -> None:
    key_path = tmp_path / "encryption.key"
    key_path.write_text("key", encoding="utf-8")

    assert _required(tmp_path, encryption_enabled=True, encryption_key_path=key_path)[1:] == [RequiredPath(path=key_path, is_directory=False, writable=False)]


def test_required_paths_missing_encryption_key_next_to_preferences_is_listed_once(tmp_path: Path) -> None:
    assert _required(tmp_path, encryption_enabled=True, encryption_key_path=tmp_path / "configuration" / "encryption.key") == [
        RequiredPath(path=tmp_path / "configuration", is_directory=True, writable=True)
    ]


def test_required_paths_without_encryption_lists_only_the_preferences(tmp_path: Path) -> None:
    key_path = tmp_path / "encryption.key"
    key_path.write_text("key", encoding="utf-8")

    assert _required(tmp_path, encryption_enabled=False, encryption_key_path=key_path) == [RequiredPath(path=tmp_path / "configuration", is_directory=True, writable=True)]


# check_paths


def test_check_paths_creates_missing_directories(tmp_path: Path) -> None:
    assert not check_paths(_required(tmp_path, encryption_enabled=True, encryption_key_path=tmp_path / "configuration" / "encryption.key"))
    assert (tmp_path / "configuration").is_dir()


def test_check_paths_reports_a_file_where_a_directory_is_needed(tmp_path: Path) -> None:
    blocked = tmp_path / "microwakeword"
    blocked.write_text("not a directory", encoding="utf-8")
    created = tmp_path / "openwakeword"

    errors = check_paths([RequiredPath(blocked, True, False), RequiredPath(created, True, False)])

    assert [(error.required.path, error.problem) for error in errors] == [(blocked, PathProblem.WRONG_TYPE)]
    assert created.is_dir()


def test_check_paths_reports_a_directory_where_a_file_is_needed(tmp_path: Path) -> None:
    errors = check_paths([RequiredPath(tmp_path, False, True)])

    assert [error.problem for error in errors] == [PathProblem.WRONG_TYPE]


@_needs_non_root
def test_check_paths_reports_a_directory_that_cannot_be_created(tmp_path: Path) -> None:
    read_only = tmp_path / "app"
    read_only.mkdir(mode=0o555)
    try:
        errors = check_paths([RequiredPath(read_only / "wakewords" / "custom", True, False)])
    finally:
        read_only.chmod(0o755)

    assert [(error.problem, error.error_number) for error in errors] == [(PathProblem.CANNOT_CREATE, errno.EACCES)]
    assert errors[0].owner == PathOwner(path=read_only, user_id=os.getuid(), group_id=os.getgid(), mode=0o555)


@_needs_non_root
def test_check_paths_reports_an_existing_directory_without_write_access(tmp_path: Path) -> None:
    download_dir = tmp_path / "microwakeword"
    download_dir.mkdir(mode=0o555)
    try:
        errors = check_paths([RequiredPath(download_dir, True, True)])
        read_only_ok = check_paths([RequiredPath(download_dir, True, False)])
    finally:
        download_dir.chmod(0o755)

    assert [error.problem for error in errors] == [PathProblem.NOT_WRITABLE]
    assert errors[0].owner is not None and errors[0].owner.path == download_dir
    assert not read_only_ok


@_needs_non_root
def test_check_paths_reports_a_preferences_file_without_write_access(tmp_path: Path) -> None:
    preferences_path = tmp_path / "preferences.json"
    preferences_path.write_text("{}", encoding="utf-8")
    preferences_path.chmod(0o444)

    errors = check_paths([RequiredPath(preferences_path, False, True)])

    assert [error.problem for error in errors] == [PathProblem.NOT_WRITABLE]


@_needs_non_root
def test_check_paths_reports_an_unreadable_key_and_accepts_a_read_only_one(tmp_path: Path) -> None:
    unreadable = tmp_path / "unreadable.key"
    unreadable.write_text("key", encoding="utf-8")
    unreadable.chmod(0o200)
    read_only = tmp_path / "read_only.key"
    read_only.write_text("key", encoding="utf-8")
    read_only.chmod(0o400)

    errors = check_paths([RequiredPath(unreadable, False, False), RequiredPath(read_only, False, False)])

    assert [(error.required.path, error.problem) for error in errors] == [(unreadable, PathProblem.NOT_READABLE)]


def test_check_paths_logs_each_decision(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    blocked = tmp_path / "microwakeword"
    blocked.write_text("not a directory", encoding="utf-8")

    with caplog.at_level(logging.DEBUG, logger="linux_voice_assistant.startup_paths"):
        check_paths([RequiredPath(blocked, True, False), RequiredPath(tmp_path / "ok", True, True)])

    assert f"Path {blocked} is not usable: wrong_type" in caplog.text
    assert f"Path {tmp_path / 'ok'} is usable (directory True, writable needed True)" in caplog.text


# log_path_errors


def test_log_path_errors_logs_one_error_per_path_with_the_own_user(caplog: pytest.LogCaptureFixture) -> None:
    first = RequiredPath(Path("/app/wakewords/custom"), True, False)
    second = RequiredPath(Path("/app/configuration/preferences.json"), False, True)

    with caplog.at_level(logging.ERROR, logger="linux_voice_assistant.startup_paths"):
        log_path_errors([_error(PathProblem.CANNOT_CREATE, first), _error(PathProblem.NOT_WRITABLE, second)])

    assert [record.levelno for record in caplog.records] == [logging.ERROR, logging.ERROR]
    assert caplog.records[0].getMessage().startswith("Cannot create the directory /app/wakewords/custom")
    assert f"LVA runs as user {os.getuid()}:{os.getgid()}" in caplog.records[1].getMessage()


# describe_path_error


def test_describe_cannot_create_names_user_owner_and_fix() -> None:
    required = RequiredPath(Path("/app/wakewords/downloaded/microwakeword"), True, True)

    message = describe_path_error(_error(PathProblem.CANNOT_CREATE, required), user_id=1000, group_id=1000)

    assert message.startswith("Cannot create the directory /app/wakewords/downloaded/microwakeword: Permission denied.")
    assert "LVA runs as user 1000:1000, /app belongs to 0:0 (mode 755)" in message
    assert "use the docker-compose.yml of the same LVA version as the image (LVA_IMAGE_TAG)" in message
    assert message.endswith("Without Docker, give user 1000 write access to /app.")


def test_describe_cannot_create_for_another_reason_gives_only_the_reason() -> None:
    required = RequiredPath(Path("/app/wakewords"), True, False)

    message = describe_path_error(_error(PathProblem.CANNOT_CREATE, required, error_number=errno.ENOSPC, reason="No space left on device"), user_id=1000, group_id=1000)

    assert message == "Cannot create the directory /app/wakewords: No space left on device."


def test_describe_not_writable_file() -> None:
    required = RequiredPath(Path("/app/configuration/preferences.json"), False, True)

    message = describe_path_error(_error(PathProblem.NOT_WRITABLE, required), user_id=1000, group_id=1000)

    assert message.startswith("LVA cannot write to the file /app/configuration/preferences.json. LVA runs as user 1000:1000")
    assert message.endswith("give user 1000 write access to /app.")


def test_describe_not_readable_file() -> None:
    required = RequiredPath(Path("/app/configuration/encryption.key"), False, False)

    message = describe_path_error(_error(PathProblem.NOT_READABLE, required), user_id=1000, group_id=1000)

    assert message.startswith("LVA cannot read the file /app/configuration/encryption.key.")
    assert "give user 1000 read access to /app" in message


def test_describe_pads_the_mode_to_three_digits() -> None:
    required = RequiredPath(Path("/app/configuration/encryption.key"), False, False)
    path_error = PathError(required=required, problem=PathProblem.NOT_READABLE, reason="", error_number=errno.EACCES, owner=PathOwner(path=required.path, user_id=0, group_id=0, mode=0))

    assert "/app/configuration/encryption.key belongs to 0:0 (mode 000)" in describe_path_error(path_error, user_id=1000, group_id=1000)


def test_describe_without_known_owner() -> None:
    required = RequiredPath(Path("/app/wakewords"), True, False)
    path_error = PathError(required=required, problem=PathProblem.CANNOT_CREATE, reason="Read-only file system", error_number=errno.EROFS, owner=None)

    message = describe_path_error(path_error, user_id=1000, group_id=1000)

    assert "LVA runs as user 1000:1000." in message
    assert "belongs to" not in message
    assert message.endswith("write access to /app/wakewords.")


def test_describe_wrong_type() -> None:
    directory_expected = RequiredPath(Path("/app/wakewords/custom"), True, False)
    file_expected = RequiredPath(Path("/app/configuration/preferences.json"), False, True)

    assert describe_path_error(_error(PathProblem.WRONG_TYPE, directory_expected), user_id=1000, group_id=1000) == (
        "/app/wakewords/custom is a file, but LVA needs a directory there. Remove or rename it."
    )
    assert describe_path_error(_error(PathProblem.WRONG_TYPE, file_expected), user_id=1000, group_id=1000).startswith("/app/configuration/preferences.json is a directory, but LVA needs a file there.")
