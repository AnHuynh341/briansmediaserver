"""Media inspection and publication for the VPS video-add picker."""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

VIDEO_TYPES = {".mkv", ".mp4", ".m4v", ".mov", ".webm", ".avi", ".ts", ".m2ts", ".mpg", ".mpeg", ".flv"}
IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp", ".avif", ".bmp", ".gif", ".tif", ".tiff"}
TEXT_CODECS = {"ass", "ssa", "subrip", "srt", "text", "webvtt", "mov_text"}
LANGUAGES = dict(eng="en", vie="vi", jpn="ja", kor="ko", chi="zh", zho="zh",
                 spa="es", fre="fr", fra="fr", ger="de", deu="de", ita="it",
                 por="pt", tha="th", ind="id", rus="ru")
LIBRARIES = {"anime": ("TV series", "VIDEO_SERIES", "episodes"),
             "youtube": ("YouTube channel", "YOUTUBE_CHANNELS", "videos")}


def natural(value):
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", str(value).casefold())]


def clean(value):
    return " ".join("".join(c if c.isprintable() else " " for c in str(value or "")).split())


def slug(title):
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    name = re.sub("[^a-z0-9]+", "-", ascii_title.lower())[:64].strip("-")
    return name or "video-" + hashlib.sha256(title.encode()).hexdigest()[:12]


def stamp(path):
    s = path.stat()
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns)


def probe(source):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-protocol_whitelist", "file", "-show_format",
         "-show_streams", "-of", "json", str(source)],
        text=True, capture_output=True, timeout=20, errors="replace",
    )
    if result.returncode:
        raise ValueError(clean(result.stderr) or "Cannot read video")
    return json.loads(result.stdout)


def tag(stream, name):
    return next((clean(v) for k, v in stream.get("tags", {}).items() if k.lower() == name), "")


def display_title(source, container, video):
    title = tag(container, "title")
    if not title:
        sidecar = source.with_suffix(".info.json")
        try:
            if not sidecar.is_symlink() and sidecar.is_file() and sidecar.stat().st_size < 8_000_000:
                data = json.loads(sidecar.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    title = clean(data.get("title"))
        except (OSError, ValueError):
            pass
    return title or tag(video, "title") or clean(source.stem) or clean(source.name)


@dataclass
class Track:
    label: str
    lang: str
    index: int | None = None
    path: Path | None = None
    signature: tuple = ()


def subtitles(source, streams, language_labels):
    tracks = []

    def add(lang, title, **kwargs):
        lang = LANGUAGES.get(lang.lower(), lang.lower())
        if not re.fullmatch(r"[a-z]{2,3}(-[a-z0-9]{2,8})*", lang):
            lang = "und"
        label = language_labels.get(lang, "Subtitle" if lang == "und" else lang)
        if title and title.casefold() != label.casefold():
            label += f" · {title}"
        # The browser selects by lang, so two English tracks need distinct keys.
        n = 1
        key = lang
        while any(t.lang == key for t in tracks):
            n += 1
            key = f"{lang}-x-{n}"
        tracks.append(Track(label if n == 1 else f"{label} ({n})", key, **kwargs))

    for s in streams:
        if s.get("codec_type") == "subtitle" and s.get("codec_name") in TEXT_CODECS:
            add(tag(s, "language"), tag(s, "title"), index=s["index"])
    for p in sorted(source.parent.iterdir(), key=natural):
        if p.suffix.lower() not in {".srt", ".vtt", ".ass", ".ssa"}:
            continue
        if not (p.stem == source.stem or p.stem.startswith(source.stem + ".")):
            continue
        if p.is_symlink() or not p.is_file():
            continue
        suffix = p.stem[len(source.stem):].lstrip(".")
        add(suffix.split(".")[0], suffix or p.suffix[1:], path=p, signature=stamp(p))
    return tracks


def image_roots(root):
    """The extra location applies only to artwork, including publication checks."""
    try:
        sync = (Path.home() / "sync").resolve(strict=True)
        if sync.is_dir() and sync != root:
            return (root, sync)
    except (OSError, RuntimeError):
        pass
    return (root,)


@dataclass(frozen=True)
class ImageFile:
    path: Path
    signature: tuple

    def check(self, root):
        resolved = self.path.resolve()
        if (self.path.is_symlink() or not any(resolved.is_relative_to(base) for base in image_roots(root))
                or not self.path.is_file() or stamp(self.path) != self.signature):
            raise ValueError(f"Thumbnail changed. Choose it again: {self.path}")


def inspect_image(path, root):
    if path.suffix.lower() not in IMAGE_TYPES:
        raise ValueError("Choose an image file")
    image = ImageFile(path, stamp(path))
    image.check(root)
    streams = probe(path).get("streams", [])
    if not any(s.get("codec_type") == "video" and s.get("width") and s.get("height")
               and s.get("codec_name") in {"mjpeg", "png", "webp", "av1", "bmp", "gif", "tiff"}
               for s in streams):
        raise ValueError("No supported picture found")
    return image


@dataclass
class Clip:
    path: Path
    signature: tuple
    title: str
    video: dict
    audio: list
    duration: float
    tracks: list[Track]
    override: str = ""
    selected: set[int] = field(default_factory=set)
    audio_index: int = 0
    transcode: bool = False
    thumbnail: ImageFile | float | None = None

    @property
    def thumbnail_label(self):
        if isinstance(self.thumbnail, ImageFile):
            return self.thumbnail.path.name
        return "Auto" if self.thumbnail is None else f"Frame at {self.thumbnail:g}s"

    @property
    def playback_title(self):
        return self.override.strip() or self.title

    @property
    def copy_video(self):
        return (not self.transcode and self.video.get("codec_name") == "h264"
                and self.video.get("pix_fmt") in {"yuv420p", "yuvj420p"}
                and "10" not in self.video.get("profile", ""))

    @property
    def copy_audio(self):
        return (bool(self.audio) and not self.transcode
                and self.audio[self.audio_index].get("codec_name") == "aac")

    @property
    def action(self):
        encode_audio = bool(self.audio) and not self.copy_audio
        if not self.copy_video:
            return "Encode both" if encode_audio else "Encode video"
        return "Encode audio" if encode_audio else "Remux"

    @property
    def chosen(self):
        return [self.tracks[i] for i in sorted(self.selected)]

    def check(self, root):
        if isinstance(self.thumbnail, ImageFile):
            self.thumbnail.check(root)
        elif self.thumbnail is not None and not 0 <= self.thumbnail < self.duration:
            raise ValueError(f"Thumbnail time outside {self.path.name}")
        for path, expected in [(self.path, self.signature)] + [
            (s.path, s.signature) for s in self.chosen if s.path
        ]:
            if not path.resolve().is_relative_to(root) or stamp(path) != expected:
                raise ValueError(f"Source changed. Select it again: {path}")


def inspect(path, labels, transcode=False):
    signature = stamp(path)
    data = probe(path)
    streams = data.get("streams", [])
    container = data.get("format", {})
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if not video or not video.get("height"):
        raise ValueError("No playable video stream")
    seconds = float(container.get("duration") or video.get("duration") or 0)
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("Missing video duration")
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    audio_index = next((i for i, s in enumerate(audio) if s.get("disposition", {}).get("default")), 0)
    tracks = subtitles(path, streams, labels)
    return Clip(path, signature, display_title(path, container, video), video, audio, seconds,
                tracks, selected={0} if tracks else set(), audio_index=audio_index, transcode=transcode)


def group_name(group):
    return (group.get("displayTitle") or group.get("displayName") or group.get("title")
            or group.get("name") or group["id"])


@dataclass
class Target:
    kind: str
    name: str
    id: str
    new: bool
    season: int = 1
    start: int = 1
    year: int = field(default_factory=lambda: datetime.now().year)
    # A queued source path, published thumbnail URL, or a local picture.
    # None keeps the current artwork or uses the first new episode.
    cover: Path | str | ImageFile | None = None

    @property
    def series(self):
        return self.kind == "anime"

    def published_covers(self, catalog):
        group = next((g for g in catalog.get("VIDEO_SERIES", []) if g["id"] == self.id), {})
        return {e["thumbnailPath"]: f"E{e['number']} · {e.get('title', '')}"
                for e in group.get("episodes", []) if e.get("thumbnailPath")}


@dataclass
class Job:
    clip: Clip
    key: str
    item: dict


def destination(catalog, target):
    """Resolve the storage folder and occupied IDs and paths in this catalog snapshot."""
    _, library, items = LIBRARIES[target.kind]
    groups = catalog.get(library, [])
    group = next((g for g in groups if g["id"] == target.id), None)
    if target.new:
        if group or any(group_name(g).casefold() == target.name.casefold() for g in groups):
            raise ValueError("Name or ID already exists. Choose the existing group or rename.")
        group = {}
    elif not group or group_name(group) != target.name:
        raise ValueError("Destination has changed. Reopen video-add.")
    if isinstance(target.cover, str) and target.cover not in target.published_covers(catalog):
        raise ValueError("The selected episode artwork has changed. Choose a series cover again.")
    folder = (group.get("sourceTitle") or group.get("title") or target.name) if target.series else target.id
    if not folder or folder in (".", "..") or re.search(r"[/\\\x00-\x1f]", folder):
        raise ValueError("Unsafe destination folder. Use a name without slashes.")
    existing = {str(i.get("number" if target.series else "id")) for i in group.get(items, [])}
    keys = {unquote(urlsplit(i.get("videoPath", "")).path).strip("/").rpartition("/")[0]
            for g in groups for i in g.get(items, [])}
    return folder, existing, keys


def check_available(ident, key, used, keys):
    if ident in used or key in keys:
        raise ValueError(f"Already in use: {key.rsplit('/', 1)[-1]}. Change the title or starting number.")


def plan(catalog, target, clips):
    """Assign stable paths for the entire batch before processing any files."""
    if not clips:
        raise ValueError("Select at least one video")
    if isinstance(target.cover, Path) and target.cover not in {clip.path for clip in clips}:
        raise ValueError("The cover episode was removed. Choose a series cover again.")
    folder, existing, keys = destination(catalog, target)
    used = set(existing)
    jobs = []
    for offset, clip in enumerate(clips):
        title = clip.playback_title
        number = target.start + offset
        ident = str(number) if target.series else slug(title)
        if not target.series and ident in used and ident not in existing:
            # Repeated titles within a channel are common. Keep the display title intact.
            ident += "-" + hashlib.sha256(bytes(clip.path)).hexdigest()[:10]
        leaf = f"S{target.season:02}E{number:02}" if target.series else ident
        key = f"{target.kind}/{folder}/{leaf}"
        check_available(ident, key, used, keys)
        used.add(ident)
        keys.add(key)
        prefix = "/" + quote(key, safe="/") + "/"
        seconds = int(clip.duration)
        item = dict(title=title, duration=f"{seconds // 60}:{seconds % 60:02}",
                    quality=f"{clip.video['height']}p", videoPath=prefix + "video.mp4",
                    thumbnailPath=prefix + "thumbnail.jpg",
                    subtitles=[dict(lang=t.lang, label=t.label, path=prefix + t.lang + ".vtt",
                                    default=i == 0) for i, t in enumerate(clip.chosen)])
        if target.series:
            item["number"] = number
        else:
            item["id"] = ident
        jobs.append(Job(clip, key, item))
    return jobs


def append_jobs(catalog, target, jobs, uploaded_cover=None):
    _, library, items = LIBRARIES[target.kind]
    groups = catalog.setdefault(library, [])
    if target.new:
        group = {"id": target.id, "description": "", items: []}
        if target.series:
            group.update(title=target.name, sourceTitle=target.name, displayTitle=target.name,
                         year=target.year, genre="TV series")
        else:
            group.update(name=target.name, sourceName=target.name, displayName=target.name)
        groups.append(group)
    else:
        group = next(g for g in groups if g["id"] == target.id)
    group[items].extend(job.item for job in jobs)
    if target.series:
        group[items].sort(key=lambda item: int(item["number"]))
        if isinstance(target.cover, Path):
            poster = next(j.item["thumbnailPath"] for j in jobs if j.clip.path == target.cover)
        elif isinstance(target.cover, ImageFile):
            if not uploaded_cover:
                raise ValueError("Series cover upload missing")
            poster = uploaded_cover
        elif target.new:
            poster = "/" + quote(jobs[0].key.rsplit("/", 1)[0]) + "/series-thumbnail.jpg"
        else:
            poster = target.cover
        if poster:
            group.update(posterPath=poster, backdropPath=poster)
    group["updatedAt"] = datetime.now(timezone.utc).isoformat()


def progress_line(seconds, duration, speed, columns, *, done=False):
    # Keep one column spare so even a narrow SSH terminal won't wrap the bar.
    width = max(0, min(72, columns - 1))
    percent = 100 if done else min(99, int(100 * seconds / duration))
    label = f"{percent:3d}%"
    if width >= 42:
        details = "Done" if done else "          ETA --:--:--"
        if not done and speed > 0 and math.isfinite(speed):
            eta = max(0, (duration - seconds) / speed)
            remaining = "   >99 h"
            if eta <= 359999:
                minutes, secs = divmod(math.ceil(eta), 60)
                hours, minutes = divmod(minutes, 60)
                remaining = f"{hours:02}:{minutes:02}:{secs:02}"
            details = f"{speed:7.2g}x  ETA {remaining}"
        label += "  " + details.ljust(22)
    size = width - len(label) - 3
    if size < 3:
        return label[:width]
    filled = int(size * percent / 100)
    return f"[{'#' * filled}{'-' * (size - filled)}] {label}"


def show_progress(lines, duration):
    seconds = speed = 0.0
    for line in lines:
        key, _, value = line.strip().partition("=")
        # FFmpeg reports microseconds under both names, including the older out_time_ms.
        if key in ("out_time_us", "out_time_ms") and value.isdecimal():
            seconds = max(seconds, int(value) / 1_000_000)
        elif key == "speed":
            try:
                speed = float(value.rstrip("x"))
            except ValueError:
                speed = 0.0
        elif key == "progress" and value == "continue":
            print("\r" + progress_line(seconds, duration, speed, shutil.get_terminal_size().columns),
                  end="", flush=True)


def ffmpeg(source, output, *args, seek=None, duration=None):
    input_options = [] if seek is None else ["-ss", str(seek)]
    interactive = duration is not None and sys.stdout.isatty()
    progress = ["-progress", "pipe:1"] if interactive else []
    command = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats",
               *progress, "-protocol_whitelist", "file", *input_options, "-i", str(source), *args, str(output)]

    def check_output():
        if not output.is_file() or not output.stat().st_size:
            raise ValueError(f"Missing output: {output.name}")

    if not interactive:
        subprocess.run(command, check=True)
        check_output()
        return

    # Keep diagnostics off the live row, without blocking on a second pipe.
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as errors:
        print(progress_line(0, duration, 0, shutil.get_terminal_size().columns), end="", flush=True)
        try:
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, text=True) as process:
                try:
                    show_progress(process.stdout, duration)
                    code = process.wait()
                except BaseException:
                    process.kill()
                    raise
                if code:
                    raise subprocess.CalledProcessError(code, command)
            check_output()
            print("\r" + progress_line(duration, duration, 0, shutil.get_terminal_size().columns, done=True),
                  end="")
        finally:
            print(flush=True)
            errors.seek(0)
            shutil.copyfileobj(errors, sys.stderr)


def make_thumbnail(source, output, seek=None):
    ffmpeg(source, output, "-frames:v", "1", "-q:v", "2", "-update", "1", seek=seek)


def encode(clip, destination):
    opts = ["-map", f"0:{clip.video['index']}"]
    if clip.audio:
        audio = clip.audio[clip.audio_index]
        opts += ["-map", f"0:{audio['index']}"]
        if clip.copy_audio:
            opts += ["-c:a", "copy"]
        else:
            opts += ["-c:a", "aac", "-b:a", "192k"]
    if clip.copy_video:
        opts += ["-c:v", "copy"]
    else:
        opts += ["-c:v", "libx264", "-crf", "20", "-pix_fmt", "yuv420p",
                 "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2"]
    movie = destination / "video.mp4"
    ffmpeg(clip.path, movie, *opts, "-map_metadata", "-1", "-metadata",
           f"title={clip.playback_title}", "-movflags", "+faststart", duration=clip.duration)
    for track in clip.chosen:
        out = destination / (track.lang + ".vtt")
        ffmpeg(track.path or clip.path, out, "-map", "0:s:0" if track.path else f"0:{track.index}",
               "-c:s", "webvtt")
        if "-->" not in out.read_text(encoding="utf-8"):
            raise ValueError(f"No cues found for {track.label}")
    if isinstance(clip.thumbnail, ImageFile):
        make_thumbnail(clip.thumbnail.path, destination / "thumbnail.jpg")
    else:
        seek = clip.thumbnail if clip.thumbnail is not None else min(clip.duration * .25, max(0, clip.duration - 1))
        make_thumbnail(movie, destination / "thumbnail.jpg", seek)


def upload(directory, remote):
    subprocess.run(["rclone", "copy", str(directory), remote, "--immutable", "--checksum", "-P"], check=True)
    subprocess.run(["rclone", "check", str(directory), remote, "--one-way", "--size-only"], check=True)


def publish_job(target, job, first, uploaded_cover, get_catalog, save_catalog):
    # Only reference artwork that has already passed verification. Apply a custom
    # cover once, or switch to a queued episode when that episode is published.
    cover = target.cover if first else None
    if isinstance(target.cover, Path):
        cover = job.clip.path if (first and target.new) or job.clip.path == target.cover else None
    current = replace(target, new=first and target.new, cover=cover)
    live = get_catalog()
    folder, used, keys = destination(live, current)
    if job.key.rsplit("/", 1)[0] != f"{current.kind}/{folder}":
        raise ValueError("The destination folder changed during upload.")
    # Re-planning a single clip could lose the suffix assigned to repeated titles.
    ident = str(job.item["number" if current.series else "id"])
    check_available(ident, job.key, used, keys)
    append_jobs(live, current, [job], uploaded_cover)
    save_catalog(live)


def publish(target, clips, root, media, remote, get_catalog, save_catalog, keep_media=False):
    jobs = plan(get_catalog(), target, clips)
    uploaded_cover = None
    if isinstance(target.cover, ImageFile):
        target.cover.check(root)
    for job in jobs:
        job.clip.check(root)
        if keep_media:
            final = media / job.key
            if final.exists() or not final.resolve().is_relative_to(media.resolve()):
                raise ValueError(f"Cannot keep media at {final}")
    media.mkdir(parents=True, exist_ok=True)
    for i, job in enumerate(jobs):
        print(f"\n[{i + 1}/{len(jobs)}] {job.clip.action} · {job.item['title']}  ->  {job.key}", flush=True)
        with tempfile.TemporaryDirectory(dir=media, prefix=".video-batch-") as tmp:
            directory = Path(tmp) / "files"
            directory.mkdir()
            job.clip.check(root)
            encode(job.clip, directory)
            job.clip.check(root)
            upload(directory, remote.rstrip("/") + "/" + job.key)
            if i == 0 and target.series and isinstance(target.cover, ImageFile):
                poster = Path(tmp) / "poster"
                poster.mkdir()
                picture = poster / "cover.jpg"
                target.cover.check(root)
                make_thumbnail(target.cover.path, picture)
                target.cover.check(root)
                # A new object keeps immutable uploads and existing cached artwork safe.
                digest = hashlib.sha256(picture.read_bytes()).hexdigest()[:24]
                filename = f"series-thumbnail-{digest}.jpg"
                picture.rename(poster / filename)
                folder = job.key.rsplit("/", 1)[0]
                upload(poster, remote.rstrip("/") + "/" + folder)
                uploaded_cover = "/" + quote(folder + "/" + filename)
            elif i == 0 and target.series and target.new and target.cover is None:
                poster = Path(tmp) / "poster"
                poster.mkdir()
                (poster / "series-thumbnail.jpg").hardlink_to(directory / "thumbnail.jpg")
                upload(poster, remote.rstrip("/") + "/" + job.key.rsplit("/", 1)[0])
            if keep_media:
                final = media / job.key
                if final.exists() or not final.resolve().is_relative_to(media.resolve()):
                    raise ValueError(f"Cannot keep media at {final}")
                final.parent.mkdir(parents=True, exist_ok=True)
                directory.rename(final)
            try:
                publish_job(target, job, i == 0, uploaded_cover, get_catalog, save_catalog)
            except (Exception, SystemExit, KeyboardInterrupt):
                print(f"R2 verified {job.key}, but publication was not confirmed. "
                      "Check the site catalog before retrying.", file=sys.stderr, flush=True)
                raise
            print(f"[{i + 1}/{len(jobs)}] Published · {job.item['title']}", flush=True)
    print(f"Published {len(jobs)} video(s) to {target.name}. Source files kept.")
