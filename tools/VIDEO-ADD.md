# VPS video-add

Run `tools/video-add` in an interactive SSH terminal. Python 3.10+ with curses and ffprobe are enough to preview. Publishing also needs FFmpeg with libx264 and AAC, rclone, and the existing `~/.config/w41it/video-add.env`. Keep `video_batch.py` and `video_picker.py` beside the executable. The picker works independently of the installed anime-add and youtube-add scripts.

## Install or update from main

Run these commands from the media repository on the VPS. They update the three picker files without switching branches or modifying your checkout. The final command creates the user-level launcher and makes a numbered backup if a previous launcher exists there.

```bash
git fetch origin main &&
mkdir -p "$HOME/.local/share/video-add-batch" "$HOME/.local/bin" &&
git archive FETCH_HEAD tools/video-add tools/video_batch.py tools/video_picker.py |
  tar -x --strip-components=1 -C "$HOME/.local/share/video-add-batch" &&
ln -sT --backup=numbered "$HOME/.local/share/video-add-batch/video-add" "$HOME/.local/bin/video-add"
```

Run `type -a video-add` to check which version your shell picks. If needed, put `$HOME/.local/bin` first in PATH or run `~/.local/bin/video-add` directly. The installed script reads the same environment file as before.

Use `video-add --preview` to try the controls with a blank catalog. Preview performs no uploads, Appwrite requests or source cleanup. Run `video-add` for the live catalog.

## Prepare a batch

Use **B** (lowercase or uppercase) to go back one step. Left, Esc, Backspace and Q never leave a menu or the summary screen.

1. Choose TV series or YouTube channel, then an existing destination or a new name. Existing series keep their internal IDs, original storage names and `anime/` paths.
2. Browse from `/srv` or set `VIDEO_SOURCE_ROOT` or `--root PATH`. All entries are visible. Symlinks, special files and non-video files are dimmed. Only readable, supported regular videos can be added. Enter opens a folder. Press B to go up one folder, or back to the destination menu at the root. Space toggles a video and A adds all supported videos in this directory. You can select across folders.
3. Right opens the highlighted selection's settings. Highlight **Display name** and press Enter to edit the current title in place. Use Left, Right, Home and End to move the cursor. Enter saves, Esc cancels the current edit, and Ctrl-U followed by Enter restores the default. Use Up and Down to move between fields and Space to toggle subtitle tracks or cycle audio and encoding. Left moves focus from the settings to the file list. Further Left presses do nothing. While typing, Left moves the cursor and B enters text. Terminals narrower than 74 columns use one panel at a time.
4. Highlight **Continue** with End and press Enter to open **Thumbnails**. Choose a video to use an automatic frame, a time in seconds or MM:SS, or an image file. The image browser starts beside the video. Choose **Go to ~/sync/** to browse synced artwork in the home directory of the VPS user running video-add. The shortcut appears when the folder exists. Use **Return to video folder** to jump back. Both per-video thumbnails and series covers support this shortcut. Use `../` to move up within either location and B to cancel. Image choices include JPG, PNG, WebP, GIF, BMP, TIFF and AVIF where supported by FFmpeg.
5. For TV series, choose **Series cover** to use a queued episode, a published episode in the same series, or an image file. New series default to the first queued thumbnail. Existing series keep their cover and backdrop unless you change them. The YouTube channel view uses the first available video thumbnail.
6. End and Enter on **Continue to summary** open the final summary. Check titles, encoding, subtitles, thumbnails and the destination. For TV series, adjust the season and first episode here. Episode numbers must remain unique across the series because the site identifies episodes by number.
7. Use B to revisit the thumbnail choices or Enter on a video to edit it in the browser. To start processing, highlight **Confirm upload** with End and press Enter. No text confirmation is required. Preview mode ends with **Finish preview** and never uploads. Ctrl-C exits. Selections are kept in memory for this session.

The default name comes from the embedded container title, matching yt-dlp `.info.json` title, or video stream title, in that order. When none is available, `Pilot [1080p].mkv` becomes `Pilot [1080p]`. Reopening the field starts with your last saved edit. The reviewed title is saved in both the site catalog and the exported MP4 metadata. The original file stays untouched.

Embedded text subtitles appear first, followed by matching SRT, VTT, ASS or SSA files such as `episode.vi.srt`. Only the first usable track starts checked. Uncheck every track for no subtitles. Bitmap subtitles require separate OCR. The first checked track becomes the playback default.

## Check the encoding plan

The MP4 row in the editor and each title in the final summary show the planned work. The video re-encode count includes **Encode video** and **Encode both**. Changing the selected audio stream or toggling forced encoding updates the plan.

| Action | Video | Selected audio, if present |
| --- | --- | --- |
| Remux | Copy | Copy |
| Encode audio | Copy | Convert to AAC |
| Encode video | Convert to H.264 8-bit | Copy |
| Encode both | Convert to H.264 8-bit | Convert to AAC |

The input extension alone never triggers a video encode. For instance, an MKV with compatible H.264 video and AC3 audio shows **Encode audio**. Highlight a file in the final summary to see the source video codec, pixel format and planned video operation. Subtitles and thumbnail extraction are separate from this count.

## Publication and recovery

After confirmation, each video's FFmpeg step uses one terminal line. The bar tracks processed video time and shows speed and estimated time remaining when space permits. It reaches 100% after FFmpeg finishes and the MP4 exists with nonzero size. Subtitles and thumbnails run quietly. R2 upload and verification follow separately. Redirected output omits live redraws, and FFmpeg errors remain visible.

The picker copies compatible H.264 8-bit 4:2:0 video and AAC audio, converting other inputs as needed. Use `--transcode` to start with forced encoding. Custom series images use versioned JPEG filenames so updating a cover preserves the previous R2 object. Each video is staged separately under `VIDEO_MEDIA_ROOT`. The picker keeps all originals, removes temporary files and retains finished local episode folders only with `--keep-media`.

Each video is published separately. The picker copies its files to R2 with immutable rclone uploads, verifies sizes, rereads the Appwrite catalog, checks the destination and saves that video before starting the next one. Look for `[1/8] Published` to confirm the catalog save. A new series uses the first episode's thumbnail until a later episode chosen as its cover is published. Existing series keep their artwork until the chosen episode is ready.

If the batch stops, previously published videos stay listed. The current video can still have files in R2 without a catalog entry if interrupted during upload or before Appwrite confirms the save. Check the printed destination and live catalog before retrying. Select only the remaining files in the existing group and verify the starting episode number. If using `--keep-media`, check for completed local folders too. Conflicting objects are never replaced.

For long uploads, start `tmux new -s video-add` on the VPS and run `video-add` inside it. Reconnect with `tmux attach -t video-add` after an SSH disconnect. The picker does not automatically resume a stopped process. Appwrite uses one shared JSON row, so avoid simultaneous catalog writes from the download worker or admin tools.

Use `--add-subtitle` to attach subtitles to a published video. Use `--legacy` for the previous installed engines. Positional sources and legacy artwork options also use that workflow, including its original source cleanup behavior. Pass `--keep-source` to those engines to keep downloads.

Run `python3 -m unittest discover -s tests -p 'test_video*.py'` from the repository to run the video tests. The integration test uses local storage only.
