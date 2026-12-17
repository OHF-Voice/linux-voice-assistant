"""Tests for finding, creating and reading the encryption key file at startup."""

import base64
import logging
import os
from pathlib import Path

import pytest

from linux_voice_assistant.encryption import encryption_key_path, read_or_create_encryption_key

# encryption_key_path


def test_encryption_key_path_defaults_to_the_preferences_directory(tmp_path: Path) -> None:
    assert encryption_key_path(None, tmp_path / "configuration" / "preferences.json") == tmp_path / "configuration" / "encryption.key"


def test_encryption_key_path_uses_the_given_file(tmp_path: Path) -> None:
    assert encryption_key_path(str(tmp_path / "my.key"), tmp_path / "preferences.json") == tmp_path / "my.key"


# read_or_create_encryption_key


def test_read_or_create_encryption_key_creates_a_missing_file(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    key_path = tmp_path / "configuration" / "encryption.key"

    with caplog.at_level(logging.WARNING, logger="linux_voice_assistant.encryption"):
        key = read_or_create_encryption_key(key_path)

    assert key is not None and len(key) == 32
    assert base64.b64decode(key_path.read_text(encoding="utf-8")) == key
    assert f"Created encryption key file: {key_path}" in caplog.text
    assert key_path.read_text(encoding="utf-8").strip() not in caplog.text


def test_read_or_create_encryption_key_reads_an_existing_file(tmp_path: Path) -> None:
    key = os.urandom(32)
    key_path = tmp_path / "encryption.key"
    key_path.write_text(base64.b64encode(key).decode(), encoding="utf-8")
    key_path.chmod(0o600)

    assert read_or_create_encryption_key(key_path) == key


def test_read_or_create_encryption_key_rejects_an_invalid_key(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    key_path = tmp_path / "encryption.key"
    key_path.write_text(base64.b64encode(b"short").decode(), encoding="utf-8")
    key_path.chmod(0o600)

    with caplog.at_level(logging.ERROR, logger="linux_voice_assistant.encryption"):
        assert read_or_create_encryption_key(key_path) is None

    assert f"Encryption key must be 32 bytes (base64), for example from: openssl rand -base64 32 ({key_path})" in caplog.text


def test_read_or_create_encryption_key_reports_a_file_that_cannot_be_read(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    key_path = tmp_path / "encryption.key"
    key_path.mkdir()

    with caplog.at_level(logging.ERROR, logger="linux_voice_assistant.encryption"):
        assert read_or_create_encryption_key(key_path) is None

    assert "Cannot read the encryption key file:" in caplog.text
