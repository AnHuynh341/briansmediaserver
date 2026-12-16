import copy
import curses as c
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import video_batch as batch
from video_picker import Picker


class ProgressTests(unittest.TestCase):
    def test_narrow_terminal_and_stable_bar_width(self):
        for columns in (12, 32, 48, 80, 140):
            lines = [batch.progress_line(0, 120, 0, columns),
                     batch.progress_line(60, 120, 1.5, columns),
                     batch.progress_line(125, 120, 0, columns),
                     batch.progress_line(120, 120, 0, columns, done=True)]
            self.assertTrue(all(len(line) < columns for line in lines))
            self.assertEqual(len({line.index("]") for line in lines}), 1)
            self.assertIn("50%", lines[1])
            self.assertIn("99%", lines[2])
            self.assertIn("100%", lines[-1])
            if columns >= 48:
                self.assertIn("ETA 00:00:40", lines[1])

    def test_progress_only_redraws_on_complete_reports(self):
        reports = """frame=10
out_time_us=N/A
speed=N/A
progress=continue
out_time_us=3000000
speed=2x
progress=continue
out_time_ms=2000000
progress=continue
out_time_us=6000000
progress=end"""
        with patch.object(sys, "stdout", io.StringIO()) as stream, \
                patch.object(shutil, "get_terminal_size", return_value=os.terminal_size((80, 24))):
            batch.show_progress(reports.splitlines(), 6)
        rendered = stream.getvalue()
        self.assertEqual(rendered.count("\r"), 3)
        self.assertEqual(rendered.count("50%"), 2)
        self.assertNotIn("\n", rendered)
        self.assertNotIn("100%", rendered)
        self.assertNotIn("frame=", rendered)

    def test_redirected_output_and_thumbnail_have_no_progress(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(subprocess, "run") as run:
            path = Path(folder) / "sample"
            path.write_bytes(b"sample")
            with patch.object(sys, "stdout", io.StringIO()):
                batch.ffmpeg(path, path, duration=120)
            with patch.object(sys.stdout, "isatty", return_value=True):
                batch.make_thumbnail(path, path)
            self.assertEqual(run.call_count, 2)
            for call in run.call_args_list:
                self.assertIn("-nostats", call.args[0])
                self.assertNotIn("-progress", call.args[0])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg unavailable")
    def test_one_completed_line_and_visible_failure(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(sys, "stdout", io.StringIO()) as out, \
                patch.object(sys, "stderr", io.StringIO()) as err:
            out.isatty = lambda: True
            source = Path(folder) / "sample.mkv"
            subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i",
                            "color=s=64x64:d=1", "-c:v", "ffv1", str(source)], check=True)
            batch.ffmpeg(source, source.with_name("copy.mkv"), "-c", "copy", duration=1)
            self.assertEqual(out.getvalue().count("\n"), 1)
            self.assertEqual(out.getvalue().count("100%"), 1)
            self.assertNotIn("frame=", out.getvalue() + err.getvalue())
            with self.assertRaises(subprocess.CalledProcessError):
                batch.ffmpeg(source, source.with_name("bad.mkv"), "-c:v", "bad_encoder", duration=1)
            self.assertIn("bad_encoder", err.getvalue())
            self.assertEqual(out.getvalue().count("100%"), 1)
            self.assertTrue(out.getvalue().endswith("\n"))


MEDIA = {
    "format": {"duration": "123.45", "tags": {"TITLE": "Display title"}},
    "streams": [
        {"index": 0, "codec_type": "video", "disposition": {"attached_pic": 1}},
        {"index": 1, "codec_type": "video", "height": 720,
         "codec_name": "h264", "pix_fmt": "yuv420p"},
        {"index": 2, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle"},
        {"index": 3, "codec_type": "subtitle", "codec_name": "ass", "tags": {"language": "eng"}},
        {"index": 4, "codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "eng"}},
    ],
}


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name).resolve()
        env = patch.dict(os.environ, {"HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.paths = [self.root / f"part-{n}.mkv" for n in (2, 10)]
        for path in self.paths:
            path.touch()
        self.series = batch.Target("anime", "A & B", "a-b", True)
        self.channel = batch.Target("youtube", "Channel", "channel", True)
        with patch.object(batch, "probe", return_value=MEDIA):
            self.clips = [batch.inspect(p, {}) for p in self.paths]

    def test_metadata_sidecars_and_first_usable_track(self):
        a, b = self.clips
        self.assertEqual(a.title, "Display title")
        self.assertEqual(a.video["index"], 1)
        self.assertEqual([s.index for s in a.chosen], [3])
        a.selected.add(1)
        self.assertEqual([s.lang for s in a.chosen], ["en", "en-x-2"])
        self.assertEqual(b.selected, {0})
        b.path.with_suffix(".info.json").write_text('{"title":"Saved title"}')
        b.path.with_suffix(".vi.srt").touch()
        data = copy.deepcopy(MEDIA)
        data["format"].pop("tags")
        data["streams"] = data["streams"][:2]
        with patch.object(batch, "probe", return_value=data):
            b = batch.inspect(b.path, {})
            self.assertEqual(b.title, "Saved title")
            self.assertEqual(b.chosen[0].lang, "vi")
            a = batch.inspect(a.path, {})
            self.assertEqual(a.title, "part-2")
            self.assertEqual(a.selected, set())

    def test_title_priority_and_filename_fallback(self):
        source = self.root / "Hà Nội - 第2話 [1080p].v2.mkv"
        source.touch()
        sidecar = source.with_suffix(".info.json")
        sidecar.write_text('{"title":"Saved title"}')
        video = {"tags": {"TITLE": "Track title"}}
        self.assertEqual(batch.display_title(source, MEDIA["format"], video), "Display title")
        self.assertEqual(batch.display_title(source, {}, video), "Saved title")
        sidecar.write_text("invalid")
        self.assertEqual(batch.display_title(source, {}, video), "Track title")
        data = copy.deepcopy(MEDIA)
        data["format"]["tags"]["TITLE"] = "  "
        with patch.object(batch, "probe", return_value=data):
            clip = batch.inspect(source, {})
        for target in (self.series, self.channel):
            for override, expected in (("", source.stem), ("Custom", "Custom"), ("  ", source.stem)):
                clip.override = override
                job = batch.plan({}, target, [self.clips[0], clip])[1]
                self.assertEqual(job.item["title"], expected)
                self.assertEqual(clip.title, source.stem)

    def test_rename_keeps_storage_path_and_rejects_episode_collisions(self):
        self.series.new = False
        group = dict(id="a-b", displayTitle="A & B", sourceTitle="Old Name", episodes=[dict(number=1)])
        catalog = dict(VIDEO_SERIES=[group])
        with self.assertRaises(ValueError):
            batch.plan(catalog, self.series, self.clips)
        self.series.start = 2
        self.clips[0].override = "Custom"
        self.clips[0].selected = {1}
        self.clips[1].selected.clear()
        jobs = batch.plan(catalog, self.series, self.clips)
        self.assertEqual(jobs[0].item["videoPath"], "/anime/Old%20Name/S01E02/video.mp4")
        self.assertEqual(jobs[0].item["title"], "Custom")
        self.assertTrue(jobs[0].item["subtitles"][0]["default"])
        self.assertEqual(jobs[1].item["subtitles"], [])

    def test_changed_source_stops_before_processing(self):
        self.paths[1].write_bytes(b"changed")
        with patch.object(batch, "encode") as encode, self.assertRaises(ValueError):
            batch.publish(self.channel, self.clips, self.root, self.root/"out", "remote", dict, Mock())
        encode.assert_not_called()

    def test_publish_before_next_encode_and_preserve_unrelated_edits(self):
        catalog = {}
        events = []

        def save(snapshot):
            events.append("save")
            if catalog:
                self.assertEqual(snapshot["other"], 42)
            catalog.update(snapshot)
            catalog["other"] = 42

        jobs = batch.plan({}, self.channel, self.clips)
        with patch.object(batch, "encode", side_effect=lambda *_: events.append("encode")), \
                patch.object(batch, "upload", side_effect=lambda *_: events.append("verified")):
            batch.publish(self.channel, self.clips, self.root, self.root/"out", "remote",
                          lambda: copy.deepcopy(catalog), save)
        self.assertEqual(events, ["encode", "verified", "save"] * 2)
        self.assertEqual(len(catalog["YOUTUBE_CHANNELS"]), 1)
        videos = catalog["YOUTUBE_CHANNELS"][0]["videos"]
        self.assertEqual(videos, [j.item for j in jobs])
        self.assertNotEqual(videos[0]["id"], videos[1]["id"])
        self.assertTrue(all(p.exists() for p in self.paths))

    def test_second_verification_failure_keeps_first_publication(self):
        save = Mock()
        with patch.object(batch, "encode"), patch.object(batch, "upload") as upload:
            upload.side_effect = [None, OSError("verification failed")]
            with self.assertRaises(OSError):
                batch.publish(self.channel, self.clips, self.root, self.root/"out", "remote", dict, save)
        save.assert_called_once()
        videos = save.call_args.args[0]["YOUTUBE_CHANNELS"][0]["videos"]
        self.assertEqual(videos, [batch.plan({}, self.channel, self.clips)[0].item])

    def test_failed_catalog_save_stops_before_next_encode(self):
        with patch.object(batch, "encode") as encode, patch.object(batch, "upload") as upload, \
                patch.object(sys, "stderr", io.StringIO()) as output, self.assertRaises(SystemExit):
            batch.publish(self.channel, self.clips, self.root, self.root/"out", "remote",
                          dict, Mock(side_effect=SystemExit(1)))
        encode.assert_called_once()
        upload.assert_called_once()
        self.assertIn("R2 verified youtube/channel/display-title", output.getvalue())

    def test_destination_created_during_upload_is_not_overwritten(self):
        save = Mock()
        conflict = {"YOUTUBE_CHANNELS": [{"id": "channel", "name": "Channel", "videos": []}]}
        with patch.object(batch, "encode"), patch.object(batch, "upload"), self.assertRaises(ValueError):
            batch.publish(self.channel, self.clips, self.root, self.root/"out", "remote",
                          Mock(side_effect=[{}, conflict]), save)
        save.assert_not_called()

    def test_conflict_on_second_episode_keeps_first_save(self):
        self.series.new = False
        base = dict(id="a-b", title="A & B", episodes=[])
        for change in (dict(sourceTitle="Moved"), dict(episodes=[dict(number=2)]),
                       dict(episodes=[dict(number=8, videoPath="/anime/A%20%26%20B/S01E02/video.mp4")])):
            with self.subTest(change=change):
                catalog = {"VIDEO_SERIES": [copy.deepcopy(base)]}
                def save(snapshot):
                    catalog.update(copy.deepcopy(snapshot))
                    catalog["VIDEO_SERIES"][0].update(change)

                saved = Mock(side_effect=save)
                with patch.object(batch, "encode"), patch.object(batch, "upload"), self.assertRaises(ValueError):
                    batch.publish(self.series, self.clips, self.root, self.root/"out", "remote",
                                  lambda: copy.deepcopy(catalog), saved)
                saved.assert_called_once()
                self.assertEqual(len(saved.call_args.args[0]["VIDEO_SERIES"][0]["episodes"]), 1)

    def test_later_cover_is_only_used_after_that_episode_is_published(self):
        self.series.cover = self.paths[1]
        for new in (True, False):
            self.series.new = new
            self.series.start = 4
            catalog = {} if new else {"VIDEO_SERIES": [
                dict(id="a-b", title="A & B", episodes=[], posterPath="old", backdropPath="old")]}
            saved = Mock(side_effect=catalog.update)
            with patch.object(batch, "encode"), patch.object(batch, "upload"):
                batch.publish(self.series, self.clips, self.root, self.root/"out", "remote",
                              lambda: copy.deepcopy(catalog), saved)
            first, last = [call.args[0]["VIDEO_SERIES"][0] for call in saved.call_args_list]
            self.assertEqual([e["number"] for e in first["episodes"]], [4])
            self.assertEqual([e["number"] for e in last["episodes"]], [4, 5])
            for key in ("posterPath", "backdropPath"):
                self.assertEqual(first[key], first["episodes"][0]["thumbnailPath"] if new else "old")
                self.assertEqual(last[key], last["episodes"][1]["thumbnailPath"])

    def picker(self, keys, width=90):
        screen = Mock()
        screen.getmaxyx.return_value = (20, width)
        screen.get_wch.side_effect = keys
        with patch.object(c, "has_colors", return_value=False), patch.object(c, "curs_set"), patch.object(c, "set_escdelay"):
            picker = Picker(screen, self.root, {}, False, False)
        picker.target = self.channel
        return picker

    def test_browser_keeps_selections_across_folders_and_back(self):
        folder = self.root / "folder"
        folder.mkdir()
        nested = folder / "another.mp4"
        nested.touch()
        (self.root / "unrelated.txt").touch()
        (self.root / "outside").symlink_to(self.root.parent)
        keys = [c.KEY_DOWN, " ", c.KEY_RIGHT, "\n", "\x15", *"Edited", "\n", c.KEY_DOWN, " ",
                c.KEY_LEFT, c.KEY_LEFT, c.KEY_UP, "\n", " ", c.KEY_LEFT, "b", c.KEY_END, "\n"]
        for width in (48, 96):
            picker = self.picker(keys, width)
            with patch.object(batch, "probe", return_value=MEDIA):
                self.assertTrue(picker.browse())
            self.assertEqual(picker.path, self.root)
            self.assertEqual(picker.order(), [nested, self.paths[0]])
            self.assertEqual(picker.cache[self.paths[0]].override, "Edited")
            self.assertEqual(picker.cache[self.paths[0]].selected, set())
            self.assertEqual(picker.cache[nested].selected, {0})
            entries = picker.entries(self.root)
            self.assertIn(("other", self.root / "unrelated.txt"), entries)
            self.assertIn(("other", self.root / "outside"), entries)
            self.assertEqual(entries[-1], ("continue", None))

    def test_only_b_steps_back(self):
        ignored = [c.KEY_LEFT, c.KEY_LEFT, c.KEY_BACKSPACE, "\x7f", "\b", "\x1b", "q"]
        picker = self.picker([*ignored, "\n", "b", *ignored, "B"])
        self.assertEqual(picker.menu("Choose", ["One"]), 0)
        self.assertIsNone(picker.menu("Choose", ["One"]))
        self.assertFalse(picker.browse())
        self.assertFalse(list(picker.screen.get_wch.side_effect))

    def test_left_and_b_in_title_are_text_editing_keys(self):
        picker = self.picker([" ", c.KEY_RIGHT, "\n", "B", "y", c.KEY_LEFT, "b", "\n",
                              c.KEY_LEFT, c.KEY_LEFT, c.KEY_END, "\n"])
        with patch.object(batch, "probe", return_value=MEDIA):
            self.assertTrue(picker.browse())
        self.assertEqual(picker.cache[self.paths[0]].override, "Display titleBby")

    def test_edit_prefilled_filename_reopen_cancel_and_reset(self):
        data = copy.deepcopy(MEDIA)
        data["format"].pop("tags")
        for width in (48, 96):
            picker = self.picker([" ", c.KEY_RIGHT, "\n", c.KEY_BACKSPACE, "3", "\n",
                                  "\n", c.KEY_HOME, "第", "\n", "\n", "!", "\x1b",
                                  c.KEY_LEFT, c.KEY_END, "\n"], width)
            with patch.object(batch, "probe", return_value=data):
                self.assertTrue(picker.browse())
            clip = picker.cache[self.paths[0]]
            self.assertEqual(clip.playback_title, "第part-3")
            self.assertEqual(clip.path.name, "part-2.mkv")
            self.assertTrue(clip.path.exists())
            rendered = [call.args[2] for call in picker.screen.addstr.call_args_list]
            self.assertIn("part-2", rendered)
            self.assertIn("第part-3", rendered)
            picker.screen.get_wch.side_effect = [c.KEY_HOME, c.KEY_RIGHT, "\n", "\x15", "\n",
                                                c.KEY_LEFT, c.KEY_END, "\n"]
            self.assertTrue(picker.browse())
            self.assertEqual(clip.playback_title, "part-2")
            self.assertEqual(clip.override, "")

    def test_sync_shortcut_for_thumbnail_and_series_cover(self):
        sync = self.home / "sync"
        (sync / "art").mkdir(parents=True)
        picture = sync / "art" / "Bìa.png"
        picture.touch()
        other = self.home / "private.jpg"
        other.touch()
        (sync / "escape").symlink_to(self.home)
        (sync / "movie.mp4").touch()
        # Enter sync, open art, skip ../, select the image.
        choose = ["\n", "\n", c.KEY_DOWN, "\n"]
        picker = self.picker(["\n", c.KEY_END, "\n", *choose,
                              c.KEY_DOWN, "\n", c.KEY_END, "\n", *choose, c.KEY_END, "\n"])
        picker.target = self.series
        picker.cache = {self.paths[0]: self.clips[0]}
        picker.selected = set(picker.cache)
        with patch.object(batch, "probe", return_value={"streams": [
            {"codec_type": "video", "codec_name": "png", "width": 80, "height": 80}
        ]}):
            self.assertTrue(picker.thumbnails({}))
        self.assertEqual(self.series.cover.path, picture)
        self.assertEqual(self.clips[0].thumbnail.path, picture)
        self.series.cover.check(self.root)
        self.clips[0].check(self.root)
        self.assertEqual(picker.path, self.root)
        with self.assertRaises(ValueError):
            picker.select(sync / "movie.mp4")
        with self.assertRaises(ValueError):
            batch.inspect_image(other, self.root)
        with self.assertRaises(ValueError):
            batch.inspect_image(sync / "escape" / other.name, self.root)
        picture.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Thumbnail changed"):
            self.series.cover.check(self.root)

    def test_sync_return_to_video_folder(self):
        (self.home / "sync").mkdir()
        folder = self.root / "series"
        folder.mkdir()
        picture = folder / "local.jpg"
        picture.touch()
        picker = self.picker(["\n", "\n", c.KEY_END, "\n"])
        with patch.object(batch, "probe", return_value={"streams": [
            {"codec_type": "video", "codec_name": "mjpeg", "width": 80, "height": 80}
        ]}):
            self.assertEqual(picker.choose_image(folder).path, picture)

    def test_summary_requires_focused_confirm_but_no_typing(self):
        keys = [c.KEY_END, c.KEY_LEFT, "\x1b", "b", c.KEY_END, "\n"]
        picker = self.picker(keys)
        with patch.object(batch, "probe", return_value=MEDIA):
            picker.select(self.paths[0])
        with patch.object(picker, "prompt", side_effect=AssertionError("Unexpected text prompt")):
            self.assertIs(picker.review({}), False)
            self.assertTrue(picker.review({}))
        rendered = [call.args[2] for call in picker.screen.addstr.call_args_list]
        self.assertTrue(any("Confirm upload" in row for row in rendered))
        self.assertFalse(any("PUBLISH" in row for row in rendered))

    def test_thumbnail_step_keeps_choices_when_going_back(self):
        keys = ["\n", c.KEY_DOWN, c.KEY_DOWN, "\n", c.KEY_DOWN, "\n",
                c.KEY_DOWN, "\n", *"00:12", "\n", c.KEY_END, "\n", "b", "b"]
        picker = self.picker(keys, width=48)
        picker.target = self.series
        picker.cache = {clip.path: clip for clip in self.clips}
        picker.selected = set(picker.cache)
        self.assertTrue(picker.thumbnails({}))
        self.assertIs(picker.review({}), False)
        self.assertFalse(picker.thumbnails({}))
        self.assertEqual(self.series.cover, self.paths[1])
        self.assertEqual(self.clips[0].thumbnail, 12)
        self.assertIsNone(self.clips[1].thumbnail)
        jobs = batch.plan({}, self.series, self.clips)
        catalog = {}
        batch.append_jobs(catalog, self.series, jobs)
        group = catalog["VIDEO_SERIES"][0]
        self.assertEqual(group["posterPath"], jobs[1].item["thumbnailPath"])
        self.assertEqual(group["backdropPath"], group["posterPath"])
        with self.assertRaisesRegex(ValueError, "removed"):
            batch.plan({}, self.series, self.clips[:1])

    def test_existing_series_preserves_or_uses_published_artwork(self):
        old = dict(number=1, title="Pilot", thumbnailPath="/anime/old/S01E01/thumbnail.jpg")
        group = dict(id="a-b", title="A & B", episodes=[old], posterPath="cover", backdropPath="backdrop")
        self.series.new = False
        self.series.start = 2
        for cover in (None, old["thumbnailPath"]):
            catalog = {"VIDEO_SERIES": [copy.deepcopy(group)]}
            self.series.cover = cover
            jobs = batch.plan(catalog, self.series, self.clips)
            batch.append_jobs(catalog, self.series, jobs)
            saved = catalog["VIDEO_SERIES"][0]
            self.assertEqual(saved["posterPath"], cover or "cover")
            self.assertEqual(saved["backdropPath"], cover or "backdrop")
        with self.assertRaisesRegex(ValueError, "artwork"):
            batch.plan({"VIDEO_SERIES": [dict(group, episodes=[])]}, self.series, self.clips)

    def test_thumbnail_time_and_image_validation(self):
        picker = self.picker([c.KEY_DOWN, "\n", *"09:59", "\n", "b"])
        picker.choose_thumbnail(self.clips[0])
        self.assertIsNone(self.clips[0].thumbnail)
        picture = self.root / "test.png"
        picture.touch()
        link = self.root / "link.jpg"
        link.symlink_to(picture)
        with self.assertRaises(ValueError):
            batch.inspect_image(link, self.root)
        with patch.object(batch, "probe", return_value={"streams": [
            {"codec_type": "video", "codec_name": "png", "width": 50, "height": 50}
        ]}):
            picker = self.picker([c.KEY_END, "\n", "\n"])
            picker.choose_thumbnail(self.clips[0])
        self.assertEqual(self.clips[0].thumbnail.path, picture)
        picture.write_bytes(b"replaced")
        with patch.object(batch, "encode") as encode, self.assertRaisesRegex(ValueError, "Thumbnail changed"):
            batch.publish(self.channel, self.clips, self.root, self.root/"out", "remote", dict, Mock())
        encode.assert_not_called()

    def test_processing_labels_match_ffmpeg_options(self):
        clip = self.clips[0]
        clip.audio = [dict(index=5, codec_name="aac"), dict(index=6, codec_name="ac3")]
        for codec, pixels, track, force, label, video, audio in [
            ("h264", "yuv420p", 0, False, "Remux", "copy", "copy"),
            ("h264", "yuv420p", 1, False, "Encode audio", "copy", "aac"),
            ("hevc", "yuv420p", 0, False, "Encode video", "libx264", "copy"),
            ("h264", "yuv420p10le", 0, False, "Encode video", "libx264", "copy"),
            ("vp9", "yuv420p", 1, False, "Encode both", "libx264", "aac"),
            ("av1", "yuv420p", 1, False, "Encode both", "libx264", "aac"),
            ("h264", "yuv420p", 0, True, "Encode both", "libx264", "aac"),
        ]:
            with self.subTest(codec=codec, track=track, force=force):
                clip.video.update(codec_name=codec, pix_fmt=pixels)
                clip.selected.clear()
                clip.audio_index = track
                clip.transcode = force
                self.assertEqual(clip.action, label)
                with patch.object(batch, "ffmpeg") as run:
                    batch.encode(clip, self.root)
                opts = run.call_args_list[0].args
                self.assertEqual(opts[opts.index("-c:v")+1], video)
                self.assertEqual(opts[opts.index("-c:a")+1], audio)
        clip.audio = []
        self.assertEqual(clip.action, "Encode video")
        clip.transcode = False
        self.assertEqual(clip.action, "Remux")

    def test_review_shows_video_count_and_action_before_long_titles(self):
        picker = self.picker(["b"], width=48)
        first, second = self.clips
        first.audio = [dict(index=5, codec_name="opus")]
        first.override = "Long title " * 20
        second.video = dict(second.video, codec_name="hevc")
        picker.cache = {clip.path: clip for clip in self.clips}
        picker.selected = set(picker.cache)
        self.assertFalse(picker.review({}))
        rendered = [call.args[2] for call in picker.screen.addstr.call_args_list]
        self.assertTrue(any("Video re-encodes  1/2" in row for row in rendered))
        self.assertTrue(any("Encode audio  Long title" in row for row in rendered))
        self.assertTrue(any("Encode video  Display title" in row for row in rendered))

    @unittest.skipUnless(all(shutil.which(x) for x in ("ffmpeg", "ffprobe", "rclone")), "media tools unavailable")
    def test_publish_image_frame_and_custom_cover(self):
        def create(source, *args):
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi",
                            "-i", source, *map(str, args)], check=True)

        def dimensions(path):
            stream = batch.probe(path)["streams"][0]
            self.assertEqual(stream["codec_name"], "mjpeg")
            return stream["width"], stream["height"]

        for path in self.paths:
            create("testsrc2=s=160x120:d=2", "-c:v", "libx264", path)
        sync = self.home / "sync"
        sync.mkdir()
        cover = sync / "Bìa.png"
        image = sync / "episode.png"
        create("color=red:s=100x140", "-frames:v", 1, cover)
        create("color=blue:s=200x100", "-frames:v", 1, image)
        clips = [batch.inspect(p, {}) for p in self.paths]
        clips[0].thumbnail = batch.inspect_image(image, self.root)
        clips[1].thumbnail = 1.25
        self.series.new = False
        self.series.cover = batch.inspect_image(cover, self.root)
        catalog = {"VIDEO_SERIES": [dict(id="a-b", title="A & B", episodes=[], posterPath="old")]}
        remote = self.root / "remote"
        folder = remote / "anime" / "A & B"
        folder.mkdir(parents=True)
        old = folder / "series-thumbnail.jpg"
        old.write_bytes(b"original")
        save = Mock(side_effect=catalog.update)
        batch.publish(self.series, clips, self.root, self.root/"out", str(remote),
                      lambda: copy.deepcopy(catalog), save)
        self.assertEqual(save.call_count, 2)
        saved = save.call_args.args[0]["VIDEO_SERIES"][0]
        self.assertEqual(len(saved["episodes"]), 2)
        self.assertEqual(saved["posterPath"], save.call_args_list[0].args[0]["VIDEO_SERIES"][0]["posterPath"])
        self.assertEqual(saved["posterPath"], saved["backdropPath"])
        self.assertEqual(dimensions(folder / Path(saved["posterPath"]).name), (100, 140))
        self.assertEqual(old.read_bytes(), b"original")
        self.assertEqual(dimensions(folder / "S01E01/thumbnail.jpg"), (200, 100))
        frame = folder / "S01E02/thumbnail.jpg"
        self.assertEqual(dimensions(frame), (160, 120))
        expected = self.root / "expected.jpg"
        batch.make_thumbnail(folder / "S01E02/video.mp4", expected, 1.25)
        self.assertEqual(frame.read_bytes(), expected.read_bytes())

    @unittest.skipUnless(all(shutil.which(x) for x in ("ffmpeg", "ffprobe", "rclone")), "media tools unavailable")
    def test_media_pipeline_with_local_rclone(self):
        srt = self.paths[0].with_suffix(".vi.srt")
        srt.write_text("1\n00:00:00,000 --> 00:00:00,700\nTest\n")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        "color=s=160x120:d=1", "-i", str(srt), "-c:v", "libx264",
                        "-c:s", "srt", "-metadata", "title=A real title", str(self.paths[0])], check=True)
        clip = batch.inspect(self.paths[0], {})
        self.assertEqual(len(clip.tracks), 2)
        clip.selected = {1}
        save = Mock()
        remote = self.root / "remote"
        out = self.root / "out"
        out.mkdir()
        (out / "unrelated").touch()
        batch.publish(self.series, [clip], self.root, out, str(remote), dict, save)
        episode = remote / "anime" / "A & B" / "S01E01"
        self.assertEqual({p.name for p in episode.iterdir()}, {"video.mp4", "thumbnail.jpg", "vi.vtt"})
        self.assertIn("Test", (episode / "vi.vtt").read_text())
        self.assertTrue((episode.parent / "series-thumbnail.jpg").is_file())
        self.assertFalse((remote / "unrelated").exists())
        self.assertTrue(clip.path.is_file())
        self.assertTrue(srt.is_file())
        self.assertEqual(save.call_args.args[0]["VIDEO_SERIES"][0]["episodes"][0]["title"], "A real title")
        metadata = batch.probe(episode / "video.mp4")["format"]
        self.assertEqual(batch.tag(metadata, "title"), "A real title")
        clip.override = "Bản đặc biệt · 第2話"
        clip.transcode = True
        batch.publish(self.channel, [clip], self.root, out, str(remote), dict, save)
        video = save.call_args.args[0]["YOUTUBE_CHANNELS"][0]["videos"][0]
        exported = remote / video["videoPath"].lstrip("/")
        self.assertEqual(video["title"], clip.override)
        self.assertEqual(batch.tag(batch.probe(exported)["format"], "title"), clip.override)
        self.assertEqual(batch.tag(batch.probe(clip.path)["format"], "title"), "A real title")

    def test_offline_mode_rejects_legacy_publication_flags(self):
        for flag in ("--legacy", "--init-appwrite", "--add-subtitle", "--series-thumbnail"):
            result = subprocess.run([sys.executable, TOOLS/"video-add", "--preview", flag],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
