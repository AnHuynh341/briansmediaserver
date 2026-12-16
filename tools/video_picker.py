"""Keyboard-only batch picker. No writes or uploads take place inside curses."""

from __future__ import annotations

import curses as c
import subprocess
import unicodedata
from pathlib import Path

import video_batch as batch

ENTER = ("\n", "\r", c.KEY_ENTER)
BACK = ("b", "B")
BOLD = c.A_BOLD
DIM = c.A_DIM
ACTIVE = c.A_REVERSE | BOLD


def cell_width(ch):
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1


def fit(text, width):
    """Clip by terminal cells, including wide CJK titles and combining marks."""
    result = []
    for ch in text:
        width -= cell_width(ch)
        if width < 0:
            break
        result.append(ch)
    return "".join(result)


def move(index, key, count, page):
    delta = {c.KEY_UP: -1, c.KEY_DOWN: 1, c.KEY_PPAGE: -page, c.KEY_NPAGE: page,
             c.KEY_HOME: -count, c.KEY_END: count}.get(key, 0)
    return max(0, min(count - 1, index + delta))


def window(index, count, height):
    top = max(0, min(index - height // 2, count - height))
    return range(top, min(count, top + height))


class Picker:
    def __init__(self, screen, root, labels, preview, transcode):
        self.screen = screen
        self.root = root
        self.labels = labels
        self.preview = preview
        self.transcode = transcode
        self.path = root
        self.index = 0
        self.cache = {}
        self.selected = set()
        self.message = ""
        self.accent = BOLD
        try:
            if c.has_colors():
                c.use_default_colors()
                c.init_pair(1, c.COLOR_CYAN, -1)
                self.accent |= c.color_pair(1)
            c.curs_set(0)
        except c.error:
            pass  # A monochrome terminal can still run the picker.
        c.set_escdelay(100)

    def put(self, y, x, text, style=0, width=None):
        size = self.w - x - 1
        if width is not None:
            size = min(size, width)
        if size <= 0 or y >= self.h:
            return
        text = "".join(ch if ch.isprintable() else " " for ch in str(text))
        self.screen.addstr(y, x, fit(text, size), style)

    def frame(self, title, help_text):
        while True:
            self.screen.erase()
            self.h, self.w = self.screen.getmaxyx()
            if self.h >= 16 and self.w >= 48:
                break
            self.put(0, 0, "Resize to 48 x 16 or larger. Ctrl-C cancels.")
            self.screen.get_wch()
        mode = "PREVIEW" if self.preview else "VIDEO ADD"
        self.put(0, 1, f" {mode} ", ACTIVE)
        self.put(0, 14, title, self.accent)
        self.put(self.h - 2, 1, self.message, BOLD)
        self.put(self.h - 1, 1, help_text, self.accent)
        self.rows = self.h - 6

    def key(self):
        key = self.screen.get_wch()
        self.message = ""
        return key

    def prompt(self, label, initial="", limit=200, inline=False):
        """Esc rolls back just this field. Keep spaces and arrow keys local to the editor."""
        value = initial
        pos = len(value)
        while True:
            if inline:
                x, y = (self.w // 2 if self.w >= 74 else 0) + 1, 5
                self.put(4, x, label.ljust(self.w), self.accent)
                self.put(y, x, " " * self.w)
                self.put(self.h-1, 1, "Enter Save   Esc Undo   Ctrl-U Clear".ljust(self.w), self.accent)
            else:
                self.frame("Edit", "Enter  Save     Esc  Cancel     Ctrl-U  Clear")
                self.put(3, 2, label, self.accent)
                x, y = 2, 5
            # Keep the cursor visible while using the full field for long names.
            before = fit(value[:pos][::-1], self.w - x - 3)[::-1]
            self.put(y, x, before)
            col = x + sum(map(cell_width, before))
            current = value[pos:pos+1] or " "
            self.put(y, col, current, ACTIVE)
            self.put(y, col + cell_width(current), value[pos+1:])
            key = self.key()
            if key == c.KEY_RESIZE:
                inline = False
            if key == "\x1b":
                return None
            if key in ENTER:
                return value.strip()
            if key == "\x15":
                value, pos = "", 0
            elif key in (c.KEY_BACKSPACE, "\x7f", "\b") and pos:
                value, pos = value[:pos-1] + value[pos:], pos - 1
            elif key == c.KEY_DC:
                value = value[:pos] + value[pos+1:]
            elif key in (c.KEY_LEFT, c.KEY_HOME):
                pos = max(0, pos - 1) if key == c.KEY_LEFT else 0
            elif key in (c.KEY_RIGHT, c.KEY_END):
                pos = min(len(value), pos + 1) if key == c.KEY_RIGHT else len(value)
            elif isinstance(key, str) and key.isprintable() and (limit is None or len(value) < limit):
                value, pos = value[:pos] + key + value[pos:], pos + 1

    def menu(self, title, labels, index=0, help_text="↑↓  Move    Enter  Choose    B  Back"):
        while True:
            self.frame(title, help_text)
            for y, i in enumerate(window(index, len(labels), self.rows), 3):
                self.put(y, 2, "  " + labels[i] + "  ", ACTIVE if i == index else 0)
            key = self.key()
            if key in BACK:
                return None
            if key in ENTER:
                return index
            index = move(index, key, len(labels), self.rows)

    def destination(self, kind, catalog):
        label, library, items = batch.LIBRARIES[kind]
        groups = sorted(catalog.get(library, []), key=lambda g: batch.natural(batch.group_name(g)))
        options = [f"+ New {label}"] + [f"{batch.group_name(g)}   ·   {len(g.get(items, []))}" for g in groups]
        while True:
            index = self.menu(f"Choose {label}", options)
            if index is None:
                return None
            if not index:
                name = self.prompt(f"New {label} name")
                if not name:
                    continue
                if any(g["id"] == batch.slug(name) or batch.group_name(g).casefold() == name.casefold()
                       for g in groups):
                    self.message = "Already exists. Choose it from the list or change the name."
                    continue
                if kind == "anime" and ("/" in name or "\\" in name or name in (".", "..")):
                    self.message = "Use a series name without slashes."
                    continue
                return batch.Target(kind, name, batch.slug(name), True)
            group = groups[index - 1]
            videos = group.get(items, [])
            start = (max((int(v["number"]) for v in videos), default=0)
                     if kind == "anime" else len(videos)) + 1
            return batch.Target(kind, batch.group_name(group), group["id"], False, start=start)

    def entries(self, directory, *, boundary=None):
        folders, videos, others = [], [], []
        for path in directory.iterdir():
            try:
                if path.is_symlink() or not path.is_file() and not path.is_dir():
                    others.append(path)
                elif path.is_dir():
                    folders.append(path)
                elif path.suffix.lower() in batch.VIDEO_TYPES:
                    videos.append(path)
                else:
                    others.append(path)
            except OSError:
                others.append(path)
        return ([("up", directory.parent)] if directory != (boundary or self.root) else []) + [
            (kind, path) for kind, paths in (("dir", folders), ("video", videos), ("other", others))
            for path in sorted(paths, key=batch.natural)
        ] + [("continue", None)]

    def select(self, path):
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(self.root):
            raise ValueError("Choose a regular video under the browser root")
        if path in self.cache:
            try:
                self.cache[path].check(self.root)
            except (ValueError, OSError):
                del self.cache[path]
        if path not in self.cache:
            self.cache[path] = batch.inspect(path, self.labels, self.transcode)
        self.selected.add(path)

    def order(self):
        return sorted(self.selected, key=lambda p: (batch.natural(p), str(p)))

    def panel(self, x, clip, focus):
        if not clip:
            self.put(4, x, "Video details", self.accent)
            self.put(6, x, "Select a video with Space.")
            self.put(7, x, "Right arrow opens its settings.", DIM)
            self.put(9, x, "A  Select all videos here")
            self.put(10, x, "End  Jump to Continue")
            self.put(11, x, "B  Back with choices saved")
            return 0
        self.put(3, x, f"{clip.video['height']}p   ·   {int(clip.duration)//60}:{int(clip.duration)%60:02d}"
                 f"   ·   {clip.video.get('codec_name', '')}", self.accent)
        self.put(4, x, "Display name · Enter to edit", DIM)
        self.put(5, x, clip.playback_title, ACTIVE if focus == 0 else BOLD)
        if clip.override:
            self.put(6, x, "Ctrl-U then Enter restores default", DIM)
        self.put(8, x, f"Subtitles ({len(clip.tracks)}) · first checked plays", self.accent)
        count = len(clip.tracks)
        if not count:
            self.put(9, x, "No text subtitles", DIM)
        for y, i in enumerate(window(max(0, focus - 1), count, self.h - 13), 9):
            track = clip.tracks[i]
            marker = "[x]" if i in clip.selected else "[ ]"
            source = "file" if track.path else f"#{track.index}"
            self.put(y, x, f" {marker} {source}  {track.label} ", ACTIVE if focus == i+1 else 0)
        audio = "None"
        if clip.audio:
            stream = clip.audio[clip.audio_index]
            codec = stream.get("codec_name", "?").upper()
            conversion = "copy" if clip.copy_audio else "→ AAC"
            audio = (f"{clip.audio_index+1}/{len(clip.audio)}  {codec} {conversion}  "
                     f"{batch.tag(stream, 'language')} {batch.tag(stream, 'title')}")
        self.put(self.h-4, x, " Audio   " + audio, ACTIVE if focus == count+1 else 0)
        mode = "Forced" if clip.transcode else "Auto"
        self.put(self.h-3, x, f" MP4     {mode} · {clip.action}", ACTIVE if focus == count+2 else 0)
        return count + 3

    def browse(self):
        entries = self.entries(self.path)
        focus = -1
        while True:
            self.index = min(self.index, len(entries)-1)
            kind, path = entries[self.index]
            count = len(self.selected)
            clip = self.cache[path] if path in self.selected else None
            help_text = ("↑↓ Move  Enter Edit/toggle  ← Files  B Back" if focus >= 0 else
                         "Space Select  → Edit  End Continue  B Back")
            self.frame(f"{count} selected  ·  {self.target.name}", help_text)
            self.put(1, 1, str(self.path), DIM)
            split = self.w // 2 if self.w >= 74 else 0
            if split or focus < 0:
                width = (split or self.w) - 2
                self.put(3, 1, f"Files   {self.index+1}/{len(entries)}  ·  A Select all", self.accent, width)
                for y, i in enumerate(window(self.index, len(entries), self.rows), 4):
                    typ, p = entries[i]
                    if typ == "continue":
                        text = f"  Continue  →  ({count})  "
                    elif typ == "up":
                        text = "  ../"
                    elif typ == "dir":
                        text = "  " + p.name + "/"
                    elif typ == "video":
                        text = ("[x] " if p in self.selected else "[ ] ") + p.name
                    else:
                        text = "    " + p.name
                    style = DIM if typ == "other" else self.accent if typ in ("dir", "continue") else 0
                    self.put(y, 1, text, ACTIVE if i == self.index and focus < 0 else style, width)
            if split or focus >= 0:
                fields = self.panel(split + 1, clip, focus)
            if not self.message and path:
                self.put(self.h-2, 1, path.name, DIM)
            key = self.key()
            if focus >= 0:
                if key in BACK or key in (c.KEY_LEFT, "\t"):
                    focus = -1
                elif key in ENTER or key == " ":
                    if focus == 0:
                        value = self.prompt("Display name · blank uses default", clip.playback_title,
                                            inline=True, limit=None)
                        if value is not None:
                            clip.override = "" if value == clip.title else value
                    elif focus <= len(clip.tracks):
                        clip.selected.symmetric_difference_update({focus - 1})
                    elif focus == fields - 2 and clip.audio:
                        clip.audio_index = (clip.audio_index + 1) % len(clip.audio)
                    elif focus == fields - 1:
                        clip.transcode = not clip.transcode
                else:
                    focus = move(focus, key, fields, self.rows)
                continue
            try:
                if key in BACK:
                    if self.path == self.root:
                        return False
                    kind, path, key = "up", self.path.parent, "\n"
                if key in ("a", "A"):
                    failed = 0
                    for typ, p in entries:
                        if typ != "video" or p in self.selected:
                            continue
                        self.put(self.h-2, 1, f"Reading {p.name}".ljust(self.w))
                        self.screen.refresh()
                        try:
                            self.select(p)
                        except (OSError, ValueError, subprocess.TimeoutExpired):
                            failed += 1
                    self.message = f"{len(self.selected)} selected  ·  {failed} unreadable"
                elif key in (*ENTER, c.KEY_RIGHT, " ", "\t"):
                    if kind in ("dir", "up") and key != " ":
                        if not path.resolve().is_relative_to(self.root) or path.is_symlink():
                            raise ValueError("Outside browser root")
                        entries = self.entries(path)
                        self.index = next((i for i, (typ, p) in enumerate(entries)
                                           if typ == "dir" and p == self.path), int(path != self.root))
                        self.path = path
                    elif kind == "video":
                        if key in (c.KEY_RIGHT, "\t"):
                            if clip:
                                focus = 0
                            else:
                                self.message = "Select this video first with Space."
                        elif clip:
                            self.selected.remove(path)
                        else:
                            self.select(path)
                    elif kind == "continue" and key in ENTER:
                        if count:
                            return True
                        self.message = "Select at least one video."
                    elif kind == "other":
                        self.message = "Only regular video files can be selected."
                else:
                    self.index = move(self.index, key, len(entries), self.rows)
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                self.message = str(error)

    def choose_image(self, directory):
        video_folder = directory
        roots = batch.image_roots(self.root)
        boundary = self.root
        while True:
            try:
                options = [(kind, path) for kind, path in self.entries(directory, boundary=boundary)
                           if kind in ("dir", "up") or
                           (kind == "other" and path.suffix.lower() in batch.IMAGE_TYPES
                            and not path.is_symlink() and path.is_file())]
            except OSError as exc:
                self.message = str(exc)
                if directory == boundary:
                    return None
                directory = directory.parent
                continue
            labels = ["../" if k == "up" else p.name + ("/" if k == "dir" else "") for k, p in options]
            if len(roots) > 1:
                if boundary == self.root:
                    options.insert(0, ("sync", roots[1]))
                    labels.insert(0, "Go to ~/sync/")
                else:
                    options.append(("video_folder", video_folder))
                    labels.append("Return to video folder")
            if not options:
                self.message = "No images in this folder."
                return None
            index = self.menu(f"Image · {directory}", labels)
            if index is None:
                return None
            kind, path = options[index]
            try:
                if kind in ("sync", "video_folder"):
                    boundary = roots[1] if kind == "sync" else self.root
                    directory = path
                elif kind in ("dir", "up"):
                    if path.is_symlink() or not path.resolve().is_relative_to(boundary):
                        raise ValueError("Outside browser root")
                    directory = path
                else:
                    return batch.inspect_image(path, self.root)
            except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                self.message = str(exc)

    def choose_thumbnail(self, clip):
        while True:
            choice = self.menu(f"Thumbnail · {clip.playback_title}",
                               ["Automatic frame", "Frame at a specific time", "Image file"])
            if choice is None:
                return
            if choice == 0:
                clip.thumbnail = None
            elif choice == 1:
                raw = self.prompt(f"Seconds or MM:SS · duration {clip.duration:g}s")
                if raw is None:
                    continue
                try:
                    parts = raw.split(":")
                    if len(parts) > 3 or any(not n.isdecimal() for n in parts[:-1]):
                        raise ValueError
                    if len(parts) == 3 and int(parts[1]) >= 60:
                        raise ValueError
                    seconds = float(parts[-1])
                    if seconds < 0 or (len(parts) > 1 and seconds >= 60):
                        raise ValueError
                    for power, n in enumerate(reversed(parts[:-1]), 1):
                        seconds += int(n) * 60 ** power
                    if not 0 <= seconds < clip.duration:
                        raise ValueError
                except (ValueError, OverflowError):
                    self.message = "Choose a time within the video."
                    continue
                clip.thumbnail = seconds
            else:
                picture = self.choose_image(clip.path.parent)
                if picture is None:
                    continue
                clip.thumbnail = picture
            return

    def covers(self, catalog, clips):
        target = self.target
        choices = {None: "First episode in batch" if target.new else "Keep current cover"}
        choices.update({clip.path: f"Queued E{target.start+i} · {clip.playback_title}"
                        for i, clip in enumerate(clips)})
        if not target.new:
            choices.update({path: "Published " + name for path, name in target.published_covers(catalog).items()})
        return choices

    def cover_label(self, catalog, clips):
        cover = self.target.cover
        if isinstance(cover, batch.ImageFile):
            return cover.path.name
        return self.covers(catalog, clips).get(cover, "Choose again · episode removed")

    def thumbnails(self, catalog):
        clips = [self.cache[p] for p in self.order()]
        target = self.target
        index = 0
        while True:
            labels = [f"{i+1}.  {clip.thumbnail_label}  ·  {clip.playback_title}"
                      for i, clip in enumerate(clips)]
            if target.series:
                labels.insert(0, "Series cover  ·  " + self.cover_label(catalog, clips))
            labels.append("[ Continue to summary ]")
            index = self.menu(f"Thumbnails · {target.name}", labels, index,
                              "Enter Choose   End Continue   B Files")
            if index is None:
                return False
            if index == len(labels) - 1:
                if isinstance(target.cover, Path) and target.cover not in self.selected:
                    self.message = "Cover episode removed. Choose a new cover."
                    index = 0
                    continue
                return True
            if target.series and index == 0:
                choices = self.covers(catalog, clips)
                selected = self.menu("Series cover", [*choices.values(), "Image file"])
                if selected == len(choices):
                    image = self.choose_image(clips[0].path.parent)
                    if image is not None:
                        target.cover = image
                elif selected is not None:
                    target.cover = list(choices)[selected]
            else:
                self.choose_thumbnail(clips[index - int(target.series)])

    def review(self, catalog):
        target = self.target
        clips = [self.cache[p] for p in self.order()]
        encodes = sum(not clip.copy_video for clip in clips)
        settings = [("Season", "season"), ("First episode", "start")] if target.series else []
        if target.series and target.new:
            settings.append(("Year", "year"))
        index = 0
        while True:
            try:
                jobs = batch.plan(catalog, target, clips)
                error = ""
            except ValueError as exc:
                jobs, error = [], str(exc)
            labels = [f"{key}   {getattr(target, attr)}" for key, attr in settings]
            for i, clip in enumerate(clips):
                title = clip.playback_title
                prefix = f"E{target.start+i:02}" if target.series else f"{i+1}."
                labels.append(f"{prefix}  {clip.action:<12}  {title}  ·  {len(clip.selected)} subs  ·  {clip.thumbnail_label}")
            labels.append("[ Finish preview ]" if self.preview else f"[ Confirm upload · {len(clips)} ]")
            last = "Finish" if self.preview else "Confirm"
            self.frame(f"Final summary · {target.name}", f"Enter Choose   End {last}   B Thumbnails")
            self.put(1, 1, f"Video re-encodes  {encodes}/{len(clips)}  ·  Originals kept",
                     self.accent if encodes else DIM)
            info = "Cover · " + self.cover_label(catalog, clips) if target.series else "YouTube channel"
            self.put(2, 1, info, DIM)
            for y, i in enumerate(window(index, len(labels), self.rows-1), 3):
                self.put(y, 1, " " + labels[i] + " ", ACTIVE if i == index else 0)
            offset = index - len(settings)
            if 0 <= offset < len(clips):
                clip = clips[offset]
                self.put(self.h-4, 1, str(clip.path), DIM)
                subs = ", ".join(t.label for t in clip.chosen) or "No subtitles"
                self.put(self.h-3, 1, f"Thumbnail · {clip.thumbnail_label}   |   {subs}")
                if not self.message and not error:
                    video = clip.video.get("codec_name", "?").upper()
                    pixel_format = clip.video.get("pix_fmt", "?")
                    action = "copy" if clip.copy_video else "→ H.264 8-bit"
                    mode = "Forced" if clip.transcode else "Auto"
                    self.put(self.h-2, 1, f"{mode} · {video} {pixel_format} {action}", self.accent)
            elif index == len(labels)-1:
                tracks = sum(len(clip.selected) for clip in clips)
                self.put(self.h-4, 1, f"{batch.LIBRARIES[target.kind][0]} · {target.name}", BOLD)
                self.put(self.h-3, 1, f"{len(clips)} video(s)  ·  {tracks} subtitle track(s)")
                if not self.message and not error:
                    self.put(self.h-2, 1, "Preview only · no uploads" if self.preview else
                             "Enter starts upload to R2 and updates catalog", self.accent)
            if error:
                self.put(self.h-2, 1, error, BOLD)
            key = self.key()
            if key in BACK:
                return False
            if key in ENTER:
                if index < len(settings):
                    label, attr = settings[index]
                    value = self.prompt(label, str(getattr(target, attr)), limit=5)
                    if value and value.isdecimal() and int(value) > 0:
                        setattr(target, attr, int(value))
                    elif value is not None:
                        self.message = "Enter a positive number."
                elif offset < len(clips):
                    path = clips[offset].path
                    entries = self.entries(path.parent)
                    found = next((i for i, (_, p) in enumerate(entries) if p == path), None)
                    if found is not None:
                        self.path, self.index = path.parent, found
                        return None
                    self.selected.remove(path)
                    self.message = "Missing video removed from selection."
                    return None
                elif jobs:
                    try:
                        if isinstance(target.cover, batch.ImageFile):
                            target.cover.check(self.root)
                        for clip in clips:
                            clip.check(self.root)
                    except (ValueError, OSError) as exc:
                        self.message = str(exc)
                        continue
                    return True
            index = move(index, key, len(labels), self.rows-1)

    def run(self, get_catalog):
        choices = ["TV series", "YouTube channel"]
        if not self.preview:
            choices.append("Add subtitles to an existing video")
        catalog = None
        while True:
            action = self.menu("Choose a library", choices)
            if action is None:
                if not self.selected or self.prompt("Type EXIT to discard this selection") == "EXIT":
                    return None
                continue
            if action == 2:
                if self.selected and self.prompt("Type EXIT to discard this selection") != "EXIT":
                    continue
                return "subtitle"
            if catalog is None:
                self.frame("Loading catalog…", "")
                self.screen.refresh()
                catalog = {} if self.preview else get_catalog()
            kind = ("anime", "youtube")[action]
            while True:
                self.target = self.destination(kind, catalog)
                if self.target is None:
                    break
                while self.browse():
                    while self.thumbnails(catalog):
                        result = self.review(catalog)
                        if result is True:
                            return self.target, [self.cache[p] for p in self.order()]
                        if result is None:  # Edit a specific video in the browser.
                            break
