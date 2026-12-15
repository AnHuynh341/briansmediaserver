# VPS video-add

Run `tools/video-add` in an interactive SSH terminal. Python 3.10+ with curses and ffprobe are enough to preview. Publishing also needs FFmpeg with libx264 and AAC, rclone, and the existing `~/.config/w41it/video-add.env`. Keep `video_batch.py` and `video_picker.py` beside the executable. The picker works independently of the installed anime-add and youtube-add scripts.

## Try it alongside an installed version

From the media repository, use a separate directory for the three files. This example reads the feature branch without switching your checkout. After merge, fetch main instead.

```bash
git fetch origin feature/video-add-batch-picker &&
mkdir -p "$HOME/.local/share/video-add-batch" &&
git archive FETCH_HEAD tools/video-add tools/video_batch.py tools/video_picker.py |
  tar -x --strip-components=1 -C "$HOME/.local/share/video-add-batch" &&
"$HOME/.local/share/video-add-batch/video-add" --preview
```

Preview uses a blank catalog. Choose a new TV series or channel to try the controls. It performs no uploads, Appwrite requests or source cleanup.

Run `~/.local/share/video-add-batch/video-add` to use the live catalog. For a temporary shortcut, run `alias video-add="$HOME/.local/share/video-add-batch/video-add"` in the current shell. Run `unalias video-add` to remove that shortcut if you did not have an alias previously.

## Prepare a batch

Use **B** (lowercase or uppercase) to go back one step. Left, Esc, Backspace and Q never leave a menu or the review screen.

1. Choose TV series or YouTube channel, then an existing destination or a new name. Existing series keep their internal IDs, original storage names and `anime/` paths.
2. Browse from `/srv` or set `VIDEO_SOURCE_ROOT` or `--root PATH`. All entries are visible. Symlinks, special files and non-video files are dimmed. Only readable, supported regular videos can be added. Enter opens a folder. Press B to go up one folder, or back to the destination menu at the root. Space toggles a video and A adds all supported videos in this directory. You can select across folders.
3. Right opens the highlighted selection's settings. Use Up and Down to move, Enter to edit the override, and Space to toggle subtitle tracks or cycle audio and encoding. Clear the override with Ctrl-U, then Enter. Esc undoes the current text edit. Left moves focus from the settings to the file list. Further Left presses do nothing. While typing, Left moves the cursor and B enters text. Terminals narrower than 74 columns use one panel at a time.
4. End jumps to **Continue**. Press Enter to review the natural path order, titles, subtitles and episode numbers. Enter on a video goes back to that file. B returns to the list. For TV series, adjust season and first episode here. Episode numbers must remain unique across the series because the site identifies episodes by number.
5. End jumps to the last action. Enter opens confirmation. Only typing `PUBLISH` and pressing Enter starts processing. Ctrl-C exits. Selections are kept in memory for this session.

Titles use the container title, matching yt-dlp `.info.json` title, then video stream title. Untagged videos fall back to Episode N or Video N. The override changes only the catalog title. Embedded text subtitles appear first, followed by matching SRT, VTT, ASS or SSA files such as `episode.vi.srt`. Only the first usable track starts checked. Uncheck every track for no subtitles. Bitmap subtitles require separate OCR. The first checked track becomes the playback default.

## Publication and recovery

The picker copies compatible H.264 8-bit 4:2:0 video and AAC audio, converting other inputs as needed. Use `--transcode` to start with forced encoding. New TV series use the first thumbnail for artwork. Each video is staged separately under `VIDEO_MEDIA_ROOT`. The picker keeps all originals, removes temporary files and retains finished local episode folders only with `--keep-media`.

Only the planned objects go to R2. The tool uses immutable rclone copies and verifies sizes before saving one catalog update. It rereads the catalog and checks the destination again before saving. Appwrite uses one shared JSON row. Avoid simultaneous publication by the download worker or admin edits during the final save.

If processing or verification fails, earlier uploads can remain in R2 without catalog entries. Check the printed destination and the live catalog before retrying, especially after a network timeout. Conflicting objects are not replaced. If using `--keep-media`, also check for completed local folders before retrying.

Use `--add-subtitle` to attach subtitles to a published video. Use `--legacy` for the previous installed engines. Positional sources and legacy artwork options also use that workflow, including its original source cleanup behavior. Pass `--keep-source` to those engines to keep downloads.

Run `python3 -m unittest discover -s tests -p 'test_video*.py'` from the repository to run the video tests. The integration test uses local storage only.
