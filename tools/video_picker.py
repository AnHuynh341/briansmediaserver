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
                x, y = (self.w // 2 if self.w >= 74 else 0) + 1, 7
                self.put(6, x, label.ljust(self.w), self.accent)
                self.put(y, x, " " * self.w)
                self.put(self.h-1, 1, "Enter Save   Esc Undo   Ctrl-U Clear".ljust(self.w), self.accent)
            else:
                self.frame("Edit", "Enter  Save     Esc  Cancel     Ctrl-U  Clear")
                self.put(3, 2, label, self.accent)
                x, y = 2, 5
            start = max(0, pos - (self.w - x - 5) // 2)
            before = value[start:pos]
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
            elif isinstance(key, str) and key.isprintable() and len(value) < limit:
                value, pos = value[:pos] + key + value[pos:], pos + 1

    def menu(self, title, labels, index=0):
        while True:
            self.frame(title, "↑↓  Move    Enter  Choose    B  Back")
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

    def entries(self, directory):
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
        return ([("up", directory.parent)] if directory != self.root else []) + [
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
        self.put(4, x, "Default display name", DIM)
        self.put(5, x, clip.title, BOLD)
        self.put(6, x, f" Override  [ {clip.override} ] ", ACTIVE if focus == 0 else 0)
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
                        value = self.prompt("Override · blank uses default", clip.override, inline=True)
                        if value is not None:
                            clip.override = value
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
                labels.append(f"{prefix}  {clip.action:<12}  {title}    ·   {len(clip.selected)} subs")
            labels.append("Finish preview" if self.preview else f"Publish {len(clips)} video(s)  →")
            self.frame(f"Review  ·  {target.name}", "Enter Edit/choose   End Last   B Back")
            self.put(1, 1, f"Video re-encodes  {encodes}/{len(clips)}  ·  Originals kept",
                     self.accent if encodes else DIM)
            self.put(2, 1, f"{batch.LIBRARIES[target.kind][0]}  ·  Remux = stream copy", DIM)
            for y, i in enumerate(window(index, len(labels), self.rows-1), 3):
                self.put(y, 1, " " + labels[i] + " ", ACTIVE if i == index else 0)
            offset = index - len(settings)
            if 0 <= offset < len(clips):
                clip = clips[offset]
                self.put(self.h-4, 1, str(clip.path), DIM)
                self.put(self.h-3, 1, ", ".join(t.label for t in clip.chosen) or "No subtitles")
                if not self.message and not error:
                    video = clip.video.get("codec_name", "?").upper()
                    pixel_format = clip.video.get("pix_fmt", "?")
                    action = "copy" if clip.copy_video else "→ H.264 8-bit"
                    mode = "Forced" if clip.transcode else "Auto"
                    self.put(self.h-2, 1, f"{mode} · {video} {pixel_format} {action}", self.accent)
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
                        return False
                    self.selected.remove(path)
                    self.message = "Missing video removed from selection."
                    return False
                elif jobs:
                    if self.preview or self.prompt(f"Type PUBLISH to upload {len(jobs)} to {target.name}") == "PUBLISH":
                        return True
                    self.message = "Nothing uploaded. Review or press B."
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
                    if self.review(catalog):
                        return self.target, [self.cache[p] for p in self.order()]
