"""Scan and organize a local movie collection. No persistent state."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import stat
from typing import Iterator

from .metadata import Movie, build_nfo, library_name, read_movie
from .storage import copy_file, publish_bytes, publish_video

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".avi", ".wmv", ".ts", ".flv", ".mov", ".m4v", ".webm"}
POSTER_EXTENSIONS = (".jpg", ".jpeg", ".png")


def _link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _exists(path: Path, *, directory: bool = False) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if _link(info) or not expected(info.st_mode):
        raise ValueError(f"拒绝链接或类型不符的路径 {path}")
    return True


def _root(path: Path, *, required: bool) -> Path:
    path = Path(os.path.abspath(path))
    for folder in (*reversed(path.parents), path):
        if not _exists(folder, directory=True) and required:
            raise FileNotFoundError(f"目录不存在 {folder}")
    return path.resolve()


def _walk(folder: Path) -> Iterator[Path]:
    for path in sorted(folder.iterdir(), key=lambda p: (p.name.casefold(), p.name)):
        info = path.lstat()
        if path.name.startswith(".") or _link(info):
            continue
        if stat.S_ISDIR(info.st_mode):
            yield from _walk(path)
        elif stat.S_ISREG(info.st_mode) and info.st_size and path.suffix.lower() in VIDEO_EXTENSIONS:
            if not any(mark in path.name.lower() for mark in (".tmp.", ".part.", ".crdownload.", ".downloading.")):
                yield path


def scan(source: Path) -> Iterator[Path]:
    """Yield nonempty media files, ignoring links, hidden names and partials."""
    yield from _walk(_root(source, required=True))


def _digest(path: Path) -> bytes:
    digest = hashlib.sha256()
    before = path.stat()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    after = path.stat()
    if (not os.path.samestat(before, after) or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns):
        raise OSError(f"读取期间文件发生变化 {path}")
    return digest.digest()


def duplicates(source: Path) -> Iterator[list[Path]]:
    """Group identical files by size and SHA-256. Count a hard-linked file only once."""
    seen = set()
    sizes = defaultdict(list)
    for path in scan(source):
        info = path.stat()
        identity = (info.st_dev, info.st_ino)
        if info.st_ino and identity in seen:
            continue
        seen.add(identity)
        sizes[info.st_size].append(path)
    for paths in sizes.values():
        if len(paths) > 1:
            groups = defaultdict(list)
            for path in paths:
                groups[_digest(path)].append(path)
            yield from (group for group in groups.values() if len(group) > 1)


@dataclass(frozen=True)
class Result:
    source: Path
    target: Path | None
    action: str
    detail: str = ""


@dataclass(frozen=True)
class _Item:
    source: Path
    movie: Movie
    folder: Path
    poster: Path | None


def _item(path: Path, output: Path, translations: dict[str, str]) -> _Item:
    sidecar = path.with_suffix(".json")
    movie = read_movie(path, sidecar if _exists(sidecar) else None, translations)
    for base in (path.stem + "-poster", path.stem):
        for ext in POSTER_EXTENSIONS:
            poster = path.with_name(base + ext)
            if _exists(poster):
                return _Item(path, movie, output / library_name(movie), poster)
    return _Item(path, movie, output / library_name(movie), None)


def _process(item: _Item, apply: bool, copy: bool) -> Result:
    path, folder = item.source, item.folder
    video = folder / (folder.name + path.suffix.lower())
    nfo = folder / (folder.name + ".nfo")
    poster = folder / (folder.name + "-poster" + item.poster.suffix) if item.poster else None
    _exists(folder, directory=True)
    present = _exists(video)
    if present and not os.path.samefile(path, video):
        if path.stat().st_size != video.stat().st_size or _digest(path) != _digest(video):
            return Result(path, video, "conflict", "已有不同内容的视频")
    if not present and folder.exists() and any(folder.iterdir()):
        return Result(path, video, "conflict", "目标文件夹已有其他内容")
    need_nfo = not _exists(nfo)
    need_poster = poster is not None and not _exists(poster)
    if present and not (need_poster or need_nfo):
        return Result(path, video, "skip", "已整理")
    changes = []
    if apply:
        _root(folder.parent, required=False)
        folder.mkdir(parents=True, exist_ok=True)
        _exists(folder, directory=True)
    if not present:
        if apply:
            changes.append(publish_video(path, video, copy=copy))
        else:
            changes.append("copy" if copy else "link-or-copy")
    if need_poster:
        if apply:
            copy_file(item.poster, poster)
        changes.append("poster")
    if need_nfo:
        if apply:
            publish_bytes(nfo, build_nfo(item.movie, poster.name if poster else None))
        changes.append("nfo")
    return Result(path, video, "done" if apply else "plan", ", ".join(changes))


def organize(source: Path, output: Path, *, apply: bool = False, copy: bool = False,
             translations: dict[str, str] | None = None) -> Iterator[Result]:
    """Preview by default. Refuse overlapping roots and ambiguous movie titles."""
    source = _root(source, required=True)
    output = _root(output, required=False)
    if source.is_relative_to(output) or output.is_relative_to(source):
        raise ValueError("输入目录与输出目录不得相同或相互包含")
    items = []
    for path in _walk(source):
        try:
            items.append(_item(path, output, translations or {}))
        except (OSError, ValueError, RecursionError) as exc:
            yield Result(path, None, "error", str(exc))
    counts = Counter(item.folder.name.casefold() for item in items)
    for item in items:
        if counts[item.folder.name.casefold()] > 1:
            yield Result(item.source, item.folder, "conflict", "多条记录生成了同一目录名")
            continue
        try:
            yield _process(item, apply, copy)
        except (OSError, ValueError) as exc:
            yield Result(item.source, item.folder, "error", str(exc))
