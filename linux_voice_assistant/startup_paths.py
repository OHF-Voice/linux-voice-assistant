"""
Checks at startup that LVA can create, read and write the directories and files it needs, and explains each problem.

Without this check a missing permission ended LVA with a bare traceback such as `PermissionError: [Errno 13] Permission denied: '/app/...'`,
or showed up only later (a wake word download from Home Assistant that fails, a setting that is not saved). The most common cause is a
Docker setup whose volumes do not match the image, for example a `docker-compose.yml` of another LVA version. So every problem names the
user LVA runs as, the owner and mode of the path that blocks it, and how to fix it.
"""

import errno
import logging
import os
import stat
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import List, Optional, Sequence

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class RequiredPath:
    """A directory or file LVA needs, and what it does with it."""

    path: Path
    is_directory: bool
    writable: bool


class PathProblem(str, Enum):
    """Why LVA cannot use a required path."""

    CANNOT_CREATE = "cannot_create"
    WRONG_TYPE = "wrong_type"
    NOT_READABLE = "not_readable"
    NOT_WRITABLE = "not_writable"


@dataclass(frozen=True)
class PathOwner:
    """Owner and permission bits of the path that blocks LVA."""

    path: Path
    user_id: int
    group_id: int
    mode: int


@dataclass(frozen=True)
class PathError:
    """A required path LVA cannot use, with what is known about the reason."""

    required: RequiredPath
    problem: PathProblem
    reason: str
    error_number: Optional[int]
    owner: Optional[PathOwner]


def required_paths(preferences_path: Path, encryption_enabled: bool, encryption_key_path: Path) -> List[RequiredPath]:
    """
    List the files LVA needs at startup. The wake word directories are checked by `load_available_wake_words()`.
    :param preferences_path: Preferences file. LVA reads and writes it, and creates it if it does not exist.
    :param encryption_enabled: Whether the ESPHome API is encrypted (`--enable-encryption`). Without it the key file is not checked.
    :param encryption_key_path: Encryption key file. LVA reads it, and creates it if it does not exist.

    A file that exists is checked itself; for a file that does not exist yet, its directory must be writable. A path listed twice is
    listed once.
    """
    paths = [_file_or_its_directory(preferences_path, writable=True)]
    if encryption_enabled:
        paths.append(_file_or_its_directory(encryption_key_path, writable=False))

    unique_paths: List[RequiredPath] = []
    for required in paths:
        if all(required.path != listed.path for listed in unique_paths):
            unique_paths.append(required)

    return unique_paths


def check_paths(paths: Sequence[RequiredPath]) -> List[PathError]:
    """
    Create missing directories and check that LVA can read, and where needed write, every required path.
    :param paths: The required paths, see `required_paths()`.
    :return: One entry per path LVA cannot use, in the order of `paths`. Empty if all are fine.
    """
    errors: List[PathError] = []
    for required in paths:
        error = _check_path(required)
        if error is None:
            _LOGGER.debug("Path %s is usable (directory %s, writable needed %s)", required.path, required.is_directory, required.writable)
        else:
            _LOGGER.debug("Path %s is not usable: %s (%s)", required.path, error.problem.value, error.reason)
            errors.append(error)

    return errors


def log_path_errors(path_errors: Sequence[PathError]) -> None:
    """
    Log each path LVA cannot use as an error, with the user and group LVA runs as.
    :param path_errors: The paths LVA cannot use, see `check_paths()`.
    """
    for path_error in path_errors:
        _LOGGER.error("%s", describe_path_error(path_error, user_id=os.getuid(), group_id=os.getgid()))


def describe_path_error(path_error: PathError, user_id: int, group_id: int) -> str:
    """
    Explain in one line why LVA cannot use a path and how to fix it.
    :param path_error: The path LVA cannot use.
    :param user_id: User id LVA runs as.
    :param group_id: Group id LVA runs as.
    """
    required = path_error.required
    kind = "directory" if required.is_directory else "file"
    if path_error.problem == PathProblem.WRONG_TYPE:
        found = "file" if required.is_directory else "directory"
        return f"{required.path} is a {found}, but LVA needs a {kind} there. Remove or rename it."

    if path_error.problem == PathProblem.CANNOT_CREATE:
        message = f"Cannot create the directory {required.path}: {path_error.reason}."
        if path_error.error_number not in (errno.EACCES, errno.EPERM, errno.EROFS):
            return message
        access = "write"
    elif path_error.problem == PathProblem.NOT_READABLE:
        message = f"LVA cannot read the {kind} {required.path}."
        access = "read"
    else:
        message = f"LVA cannot write to the {kind} {required.path}."
        access = "write"

    message += f" LVA runs as user {user_id}:{group_id}"
    owner = path_error.owner
    if owner is not None:
        message += f", {owner.path} belongs to {owner.user_id}:{owner.group_id} (mode {owner.mode:03o})"

    fix_path = owner.path if owner is not None else required.path
    return (
        f"{message}. In Docker, the path must be on a volume of the docker-compose.yml, and the fix-permissions service must hand it to user"
        f" {user_id}:{group_id}: use the docker-compose.yml of the same LVA version as the image (LVA_IMAGE_TAG). Without Docker, give user"
        f" {user_id} {access} access to {fix_path}."
    )


def _file_or_its_directory(path: Path, writable: bool) -> RequiredPath:
    """Require the file if it exists, otherwise a writable directory to create it in."""
    if path.exists():
        return RequiredPath(path=path, is_directory=False, writable=writable)

    return RequiredPath(path=path.parent, is_directory=True, writable=True)


def _check_path(required: RequiredPath) -> Optional[PathError]:
    """Check one required path, creating it first if it is a missing directory."""
    path = required.path
    if path.exists() and path.is_dir() != required.is_directory:
        return _path_error(required, PathProblem.WRONG_TYPE, reason="wrong type", error_number=None)

    if required.is_directory:
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            return _path_error(required, PathProblem.CANNOT_CREATE, reason=error.strerror or str(error), error_number=error.errno)

    read_mode = os.R_OK | os.X_OK if required.is_directory else os.R_OK
    if not os.access(path, read_mode):
        return _path_error(required, PathProblem.NOT_READABLE, reason="no read access", error_number=errno.EACCES)

    write_mode = os.W_OK | os.X_OK if required.is_directory else os.W_OK
    if required.writable and not os.access(path, write_mode):
        return _path_error(required, PathProblem.NOT_WRITABLE, reason="no write access", error_number=errno.EACCES)

    return None


def _path_error(required: RequiredPath, problem: PathProblem, reason: str, error_number: Optional[int]) -> PathError:
    """Collect the owner of the blocking path for a problem."""
    return PathError(required=required, problem=problem, reason=reason, error_number=error_number, owner=_blocking_owner(required.path))


def _blocking_owner(path: Path) -> Optional[PathOwner]:
    """Return owner and mode of the path itself if it exists, otherwise of the nearest existing directory above it."""
    for candidate in (path.absolute(), *path.absolute().parents):
        try:
            candidate_stat = candidate.stat()
        except OSError:
            continue
        return PathOwner(path=candidate, user_id=candidate_stat.st_uid, group_id=candidate_stat.st_gid, mode=stat.S_IMODE(candidate_stat.st_mode))

    return None
