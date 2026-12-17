"""
Finds, creates and reads the encryption key file of the ESPHome API at startup.

Keeps the decisions around the key file (where it is, whether it is created, how a bad file is reported) out of `__main__.py`.
Reading and writing the file itself is done by the key file functions of `api_server.py`.
"""

import logging
from pathlib import Path
from typing import Optional

from .api_server import create_encryption_key_file, load_encryption_key_file

_LOGGER = logging.getLogger(__name__)


def encryption_key_path(encryption_key_file: Optional[str], preferences_path: Path) -> Path:
    """
    Return the encryption key file to use when `--enable-encryption` is set.
    :param encryption_key_file: Value of `--encryption-key-file`, or None if it is not given.
    :param preferences_path: Preferences file. Without `--encryption-key-file` the key is `encryption.key` next to it.
    """
    return Path(encryption_key_file) if encryption_key_file else preferences_path.parent / "encryption.key"


def read_or_create_encryption_key(key_path: Path) -> Optional[bytes]:
    """
    Read the encryption key, creating the file with a new random key first if it does not exist.
    :param key_path: Encryption key file.
    :return: The key (32 bytes), or None if the file cannot be created or read or holds no valid key. The reason is logged as an error then.

    A new file is logged as a warning with its path, never with the key: logs are less protected than the key file.
    """
    try:
        if not key_path.exists():
            create_encryption_key_file(key_path)
            _LOGGER.warning("Created encryption key file: %s. Home Assistant will ask for this key, read it from that file.", key_path)
        return load_encryption_key_file(key_path)
    except OSError as err:
        _LOGGER.error("Cannot read the encryption key file: %s", err)
    except ValueError as err:
        _LOGGER.error("%s (%s)", err, key_path)

    return None
