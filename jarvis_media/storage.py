"""Publish local media files without replacing existing paths."""

import errno
import os
import shutil
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Iterator


def _check_destination(dest: Path) -> None:
    try:
        dest.lstat()
    except FileNotFoundError:
        return
    raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), dest)


def _regular_source(source: Path) -> os.stat_result:
    info = source.lstat()
    reparse = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    if not stat.S_ISREG(info.st_mode) or reparse:
        raise OSError(errno.EINVAL, "Expected a regular file", source)
    return info


def _snapshot(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _verify_source(source: Path, expected: os.stat_result, observed: os.stat_result) -> None:
    if _snapshot(observed) != _snapshot(expected):
        raise OSError(errno.EIO, "Source changed during copy", source)


def _link_unsupported(exc: OSError) -> bool:
    if isinstance(exc, (FileExistsError, FileNotFoundError, PermissionError)):
        return False
    return exc.errno in (errno.EXDEV, errno.EOPNOTSUPP, errno.ENOSYS, errno.EMLINK) or (
        getattr(exc, "winerror", None) in (1, 17, 50, 1142)
    )


def _link(source: Path, dest: Path) -> None:
    try:
        os.link(source, dest, follow_symlinks=False)
    except OSError:
        _check_destination(dest)
        raise


@contextmanager
def _staged_writer(dest: Path) -> Iterator[BinaryIO]:
    _check_destination(dest)
    fd, name = tempfile.mkstemp(prefix=".jarvis-", suffix=".part", dir=dest.parent)
    temporary = Path(name)
    renamed = False
    try:
        with os.fdopen(fd, "wb") as stream:
            yield stream
            stream.flush()
            os.fsync(stream.fileno())

        try:
            _link(temporary, dest)
        except OSError as exc:
            # Renaming within a directory on Windows fails if the target exists.
            if os.name != "nt" or not _link_unsupported(exc):
                raise
            try:
                os.rename(temporary, dest)
                renamed = True
            except OSError:
                _check_destination(dest)
                raise
    finally:
        if not renamed:
            temporary.unlink(missing_ok=True)


def publish_bytes(dest: Path, data: bytes) -> None:
    """Write bytes to a new file in an existing directory."""
    with _staged_writer(dest) as stream:
        stream.write(data)


def copy_file(source: Path, dest: Path) -> None:
    """Copy a stable regular file to a new path."""
    _check_destination(dest)
    expected = _regular_source(source)
    flags = (
        os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    with os.fdopen(os.open(source, flags), "rb") as source_stream:
        _verify_source(source, expected, os.fstat(source_stream.fileno()))
        with _staged_writer(dest) as dest_stream:
            shutil.copyfileobj(source_stream, dest_stream, length=1024 * 1024)
            if dest_stream.tell() != expected.st_size:
                raise OSError(errno.EIO, "Copied size differs from the source", source)
            _verify_source(source, expected, os.fstat(source_stream.fileno()))
            _verify_source(source, expected, _regular_source(source))


def publish_video(source: Path, dest: Path, *, copy: bool = False) -> str:
    """Try a hard link first unless a separate copy is requested."""
    _check_destination(dest)
    _regular_source(source)
    if not copy:
        try:
            _link(source, dest)
        except OSError as exc:
            if not _link_unsupported(exc):
                raise
        else:
            return "linked"
    copy_file(source, dest)
    return "copied"
