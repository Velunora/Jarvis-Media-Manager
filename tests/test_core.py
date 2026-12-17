import errno
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from jarvis_media import duplicates, organize, scan
from jarvis_media import storage


class MediaTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "input"
        self.output = self.root / "library"
        self.source.mkdir()

    def media(self, filename, content=b"sample video"):
        path = self.source / filename
        path.write_bytes(content)
        return path


class LibraryTests(MediaTestCase):
    def test_local_translation_preserves_original_and_year(self):
        self.media("Lake Walk (2025).mp4")
        result, = organize(self.source, self.output, apply=True, translations={"Lake Walk": "湖畔漫步"})
        self.assertEqual(result.target.name, "湖畔漫步 (2025).mp4")
        nfo = ET.parse(result.target.with_suffix(".nfo"))
        self.assertEqual(nfo.findtext("originaltitle"), "Lake Walk")
        self.assertEqual(nfo.findtext("title"), "湖畔漫步")

    def test_linked_folder_cannot_redirect_output(self):
        self.media("Clip.mp4")
        self.output.mkdir()
        try:
            (self.output / "Clip").symlink_to(self.source, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        result, = organize(self.source, self.output, apply=True)
        self.assertEqual(result.action, "error")
        self.assertFalse((self.source / "Clip.nfo").exists())

    def test_cli_preview_creates_nothing_and_keeps_source(self):
        video = self.media("Night Sky (2024).MKV")
        run = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-m", "jarvis_media",
             "organize", str(self.source), str(self.output)],
            capture_output=True, text=True, encoding="utf-8", check=True, timeout=10,
        )
        self.assertIn("[plan]", run.stdout)
        self.assertIn("Night Sky (2024).mkv", run.stdout)
        self.assertFalse(self.output.exists())
        self.assertEqual(video.read_bytes(), b"sample video")

    def test_applies_metadata_and_local_poster_as_sidecars(self):
        video = self.media("clip.MP4")
        self.media("clip-poster.png", b"sample poster")
        details = {"title": "星空 & <海>", "year": 2024,
                   "plot": "A & B < C", "genres": ["Documentary"], "actors": ["A & B"]}
        video.with_suffix(".json").write_text(json.dumps(details), encoding="utf-8")
        result, = organize(self.source, self.output, apply=True, copy=True)
        target = self.output / "星空 & 海 (2024)" / "星空 & 海 (2024).mp4"
        self.assertEqual((result.action, result.target), ("done", target))
        self.assertEqual(target.read_bytes(), video.read_bytes())
        self.assertFalse(os.path.samefile(video, target))
        poster = target.with_name(target.stem + "-poster.png")
        self.assertEqual(poster.read_bytes(), b"sample poster")
        movie = ET.parse(target.with_suffix(".nfo")).getroot()
        self.assertEqual(movie.tag, "movie")
        self.assertEqual(movie.findtext("title"), details["title"])
        self.assertEqual(movie.findtext("year"), "2024")
        self.assertEqual(movie.findtext("plot"), details["plot"])
        self.assertEqual(movie.findtext("genre"), "Documentary")
        self.assertEqual(movie.findtext("actor/name"), "A & B")
        self.assertEqual(movie.findtext("art/poster"), poster.name)

    def test_repeated_organize_preserves_existing_sidecars(self):
        video = self.media("Quiet Shore.mkv")
        self.media("Quiet Shore-poster.jpg", b"source poster")
        first, = organize(self.source, self.output, apply=True)
        nfo = first.target.with_suffix(".nfo")
        poster = first.target.with_name("Quiet Shore-poster.jpg")
        nfo.write_bytes(b"<movie><title>User title</title></movie>")
        poster.write_bytes(b"user-selected poster")
        again, = organize(self.source, self.output, apply=True)
        self.assertEqual(again.action, "skip")
        self.assertTrue(os.path.samefile(video, first.target))
        self.assertEqual(nfo.read_bytes(), b"<movie><title>User title</title></movie>")
        self.assertEqual(poster.read_bytes(), b"user-selected poster")

    def test_existing_different_video_is_reported_without_overwrite(self):
        self.media("Example.mp4", b"new")
        target_dir = self.output / "Example"
        target_dir.mkdir(parents=True)
        target = target_dir / "Example.mp4"
        target.write_bytes(b"old")
        result, = organize(self.source, self.output, apply=True, copy=True)
        self.assertEqual(result.action, "conflict")
        self.assertEqual(target.read_bytes(), b"old")
        self.assertFalse(target.with_suffix(".nfo").exists())

    def test_ambiguous_title_does_not_create_a_directory(self):
        self.media("Example.mp4")
        self.media("Example.mkv")
        results = list(organize(self.source, self.output, apply=True))
        self.assertEqual([result.action for result in results], ["conflict", "conflict"])
        self.assertFalse(self.output.exists())

    def test_rejects_overlapping_roots(self):
        for output in (self.source, self.source / "nested", self.root):
            with self.subTest(output=output), self.assertRaises(ValueError):
                list(organize(self.source, output, apply=True))
        self.assertEqual(list(self.source.iterdir()), [])

    def test_local_metadata_cannot_escape_output_and_rejects_bad_year(self):
        video = self.media("clip.mkv")
        metadata = video.with_suffix(".json")
        metadata.write_text('{"year": true}', encoding="utf-8")
        result, = organize(self.source, self.output, apply=True)
        self.assertEqual(result.action, "error")
        self.assertFalse(self.output.exists())
        metadata.write_text(json.dumps({"title": "../outside"}), encoding="utf-8")
        result, = organize(self.source, self.output, apply=True)
        self.assertEqual(result.action, "done")
        self.assertEqual(result.target.parent.parent, self.output)
        self.assertFalse((self.root / "outside").exists())

    def test_duplicate_detection_ignores_partials_and_hard_link_aliases(self):
        first = self.media("a.mkv", b"equal")
        alias = self.source / "b.mkv"
        os.link(first, alias)
        duplicate = self.media("copy.mp4", b"equal")
        distinct = self.media("z.mp4", b"other")
        self.media("skip.part.mp4")
        self.media(".hidden.mp4")
        self.media("empty.mp4", b"")
        self.assertEqual(set(scan(self.source)), {first, alias, duplicate, distinct})
        group, = duplicates(self.source)
        self.assertEqual(set(group), {first, duplicate})


class StorageTests(MediaTestCase):
    def test_cross_volume_link_error_falls_back_to_a_copy(self):
        video = self.media("video.mkv")
        target = self.root / "copy.mkv"
        link = os.link

        def cross_volume(source, dest, **kwargs):
            if source == video:
                raise OSError(errno.EXDEV, "cross-volume link")
            return link(source, dest, **kwargs)

        with patch.object(storage.os, "link", side_effect=cross_volume):
            self.assertEqual(storage.publish_video(video, target), "copied")
        self.assertEqual(video.read_bytes(), target.read_bytes())
        self.assertFalse(os.path.samefile(video, target))

    def test_permission_error_does_not_fall_back(self):
        video = self.media("video.mkv")
        dest = self.root / "copy.mkv"
        denied = PermissionError(errno.EACCES, "permission denied")
        with patch.object(storage.os, "link", side_effect=denied):
            with self.assertRaises(PermissionError):
                storage.publish_video(video, dest)
        self.assertFalse(dest.exists())

    def test_destination_created_during_write_is_preserved(self):
        dest = self.root / "movie.nfo"

        def competing_link(source, target, **kwargs):
            target.write_bytes(b"another writer")
            raise FileExistsError(errno.EEXIST, "target exists")

        with patch.object(storage.os, "link", side_effect=competing_link):
            with self.assertRaises(FileExistsError):
                storage.publish_bytes(dest, b"our sidecar")
        self.assertEqual(dest.read_bytes(), b"another writer")
        self.assertEqual(list(self.root.glob(".jarvis-*.part")), [])

    def test_changed_source_aborts_copy_and_cleans_staging(self):
        video = self.media("video.mkv")
        dest = self.root / "copy.mkv"
        copy_fileobj = shutil.copyfileobj

        def changing_copy(source, target, length):
            copy_fileobj(source, target, length)
            with video.open("ab") as writer:
                writer.write(b"additional data")

        with patch.object(storage.shutil, "copyfileobj", side_effect=changing_copy):
            with self.assertRaises(OSError):
                storage.copy_file(video, dest)
        self.assertFalse(dest.exists())
        self.assertEqual(list(self.root.glob(".jarvis-*.part")), [])


if __name__ == "__main__":
    unittest.main()
