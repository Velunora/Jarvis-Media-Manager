"""Local movie descriptions and XML sidecars."""

from dataclasses import dataclass
import json
from pathlib import Path
import re
import unicodedata
from xml.etree import ElementTree as ET


@dataclass(frozen=True)
class Movie:
    title: str
    year: int | None = None
    originaltitle: str = ""
    plot: str = ""
    director: str = ""
    genres: tuple[str, ...] = ()
    actors: tuple[str, ...] = ()


def _text(value: object) -> str:
    if not isinstance(value, str) or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", value):
        raise ValueError("元数据应为有效文本")
    return value.strip()


def read_mapping(path: Path) -> dict:
    with path.open("rb") as stream:
        raw = stream.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("元数据超过 1 MiB")
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("元数据必须是 JSON 对象")
    return data


def read_movie(video: Path, sidecar: Path | None, translations: dict[str, str]) -> Movie:
    """Use a local title when provided, otherwise keep the filename and optional year."""
    match = re.fullmatch(r"(.+?)\s*\(([12]\d{3})\)", video.stem)
    title = match[1] if match else video.stem
    year = int(match[2]) if match else None
    data = read_mapping(sidecar) if sidecar else {}
    extra = set(data) - set(Movie.__annotations__)
    if extra:
        raise ValueError("未知元数据字段 " + ", ".join(sorted(extra)))

    title = _text(data.get("title", title))
    original = _text(data.get("originaltitle", ""))
    if title in translations:
        original = original or title
        title = _text(translations[title])
    year = data.get("year", year)
    if not title:
        raise ValueError("片名不能为空")
    if year is not None and (type(year) is not int or not 1000 <= year <= 2999):
        raise ValueError("年份必须为四位整数")

    def values(key: str) -> tuple[str, ...]:
        items = data.get(key, [])
        if not isinstance(items, list):
            raise ValueError(f"{key} 必须为字符串数组")
        return tuple(filter(None, map(_text, items)))

    return Movie(title, year, original,
                 _text(data.get("plot", "")), _text(data.get("director", "")),
                 values("genres"), values("actors"))


def library_name(movie: Movie) -> str:
    """Keep the title within a single portable path component."""
    title = unicodedata.normalize("NFC", movie.title)
    title = re.sub(r'[\\/:*?"<>|\x00-\x1f]', ' ', title)
    title = " ".join(title.split()).strip(" .")
    title = title.encode("utf-8")[:200].decode("utf-8", "ignore").rstrip(" .")
    if not title:
        raise ValueError("清理文件名后片名为空")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])", title.split(".")[0].rstrip()):
        title = "_" + title
    return f"{title} ({movie.year})" if movie.year else title


def build_nfo(movie: Movie, poster: str | None = None) -> bytes:
    """Serialize a movie without external IDs or remote artwork."""
    root = ET.Element("movie")
    ET.SubElement(root, "title").text = movie.title
    if movie.originaltitle and movie.originaltitle != movie.title:
        ET.SubElement(root, "originaltitle").text = movie.originaltitle
    for key in ("year", "plot", "director"):
        value = getattr(movie, key)
        if value:
            ET.SubElement(root, key).text = str(value)
    for genre in movie.genres:
        ET.SubElement(root, "genre").text = genre
    for order, name in enumerate(movie.actors):
        actor = ET.SubElement(root, "actor")
        ET.SubElement(actor, "name").text = name
        ET.SubElement(actor, "order").text = str(order)
    if poster:
        ET.SubElement(root, "thumb").text = poster
        ET.SubElement(ET.SubElement(root, "art"), "poster").text = poster
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"
