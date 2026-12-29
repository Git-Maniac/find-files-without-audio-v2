# Find Video Files Without Audio

## Overview
This repository contains a Python script that can check video files to determine if they have audio. Silent audio tracks can also be detected by the script. In such cases, the file is renamed.

This repository is a fork of [Kembec/find-files-without-audio](https://github.com/Kembec/find-files-without-audio) by Kembec. Thanks to Kembec!

## Renaming files

| Situation | Result |
|---|---|
| The video has no audio track | `video.mp4` -> `video_no_audio.mp4` |
| The audio track is silent (only with `--silent`) | `video.mp4` -> `video_silent.mp4` |

Files that already end in `_no_audio` or `_silent` are skipped, so you can safely run it again. An existing file is never overwritten.

### Requirements
- Python 3.13 or newer (no extra packages needed)
- `ffprobe` (and `ffmpeg` for `--silent`) from FFmpeg. They are found in your `PATH` or in the folder of the script (including subfolders, e.g. `bin\ffprobe.exe` on Windows or `bin/ffprobe` on Linux/macOS).
- FFmpeg download (`ffprobe` is always needed, `ffmpeg` only for `--silent`; the download contains both): <https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/tag/latest> (e.g. the `win64` build for Windows or `linux64` for Linux; unpack it next to the script, or install it into the `PATH`).
- Works on Windows, Linux and macOS. The easiest way on Linux and macOS is your package manager (e.g. `sudo apt install ffmpeg` or `brew install ffmpeg`), so that `ffprobe` and `ffmpeg` are in the `PATH`.

### Usage
```bash
python find_files_without_audio.py [options] FOLDER [FOLDER ...]
```

| Option | Meaning |
|---|---|
| `--dry-run` | Only show what **would** be renamed. Nothing is changed. Recommended for the first run. |
| `--silent` | Also detect audio tracks that exist but contain only silence. |
| `--threads=N` | Check `N` videos at the same time (default: 8, must be a whole number of 1 or more). |

Examples:
```bash
# Preview only
python find_files_without_audio.py --dry-run "X:\path\to\videos"    # Windows
python3 find_files_without_audio.py --dry-run ~/Videos              # Linux / macOS

# Also find silent tracks, several folders, 12 threads
python find_files_without_audio.py --silent --threads=12 "X:\path\to\A" "X:\path\to\B" "X:\path\to\C" ...
```

Replace `\path\to\videos` with the actual path where your video files are stored.

### How silence is detected
With `--silent`, `ffmpeg` measures the loudest moment of the audio track (`volumedetect`). A track whose loudest moment is not louder than **-60 dB** counts as silent (digital silence is about -91 dB, real sound is usually well above -45 dB). The threshold is the constant `SILENCE_THRESHOLD_DB` at the top of the script.

To stay fast, the script first measures only 4 seconds starting at second 5. If that is loud enough, the video has sound and is done. Only otherwise (silent or very short videos) the whole audio track is measured.

### Output and log
- One line per video with its full path, a progress counter (`[17/250]`), and statistics at the end (with sound, no audio track, silent, unreadable files, ...).
- Unreadable or broken files are listed separately and are **not** renamed.
- Everything on the screen is also written to a log file next to the script, named like `find_files_without_audio_2026-12-06_19-30-00.log`.

### Note
Renaming cannot be undone automatically. Run with `--dry-run` first and check the result.


