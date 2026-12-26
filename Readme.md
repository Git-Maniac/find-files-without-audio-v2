# Find Video Files Without Audio

## Overview
This repository contains two versions: a [Python version](#python-version) that renames files instead of moving them and can also detect silent audio tracks, and the original [Bash script](#bash-script) by Kembec, which moves files without audio to a subfolder.

## Python version

`find_files_without_audio.py` is a Python port with more features. Instead of moving files, it **marks them in the file name**:

| Situation | Result |
|---|---|
| The video has no audio track | `video.mp4` -> `video_no_audio.mp4` |
| The audio track is silent (only with `--silent`) | `video.mp4` -> `video_silent.mp4` |

Files that already end in `_no_audio` or `_silent` are skipped, so you can safely run it again. An existing file is never overwritten.

### Requirements
- Python 3.7 or newer (no extra packages needed)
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
python find_files_without_audio.py --dry-run "D:\Videos"          # Windows
python3 find_files_without_audio.py --dry-run ~/Videos            # Linux / macOS

# Also find silent tracks, several folders, 12 threads
python find_files_without_audio.py --silent --threads=12 "D:\Videos\A" "D:\Videos\B"
```

### How silence is detected
With `--silent`, `ffmpeg` measures the loudest moment of the audio track (`volumedetect`). A track whose loudest moment is not louder than **-60 dB** counts as silent (digital silence is about -91 dB, real sound is usually well above -45 dB). The threshold is the constant `SILENCE_THRESHOLD_DB` at the top of the script.

To stay fast, the script first measures only 4 seconds starting at second 5. If that is loud enough, the video has sound and is done. Only otherwise (silent or very short videos) the whole audio track is measured.

### Output and log
- One line per video with its full path, a progress counter (`[17/250]`), and statistics at the end (with sound, no audio track, silent, unreadable files, ...).
- Unreadable or broken files are listed separately and are **not** renamed.
- Everything on the screen is also written to a log file next to the script, named like `find_files_without_audio_2026-12-06_19-30-00.log`.

### Note
Renaming cannot be undone automatically. Run with `--dry-run` first and check the result.

## Bash script

`find-files-without-audio.sh` is the original version. This repository is a fork of [Kembec/find-files-without-audio](https://github.com/Kembec/find-files-without-audio) by Kembec. Thanks to Kembec!

This simple Bash script checks video files within a specified directory for audio tracks. If a video file lacks an audio track, the script moves it to a `no_audio` subdirectory within its original location. It supports several video formats including MP4, AVI, MOV, MKV, and WebM.

### Requirements
- FFmpeg (only `ffprobe` is used): The script uses `ffprobe` from the FFmpeg suite to inspect audio streams in video files. Ensure FFmpeg is installed and `ffprobe` is available in your system's PATH. Download FFmpeg from <https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/tag/latest>.

### Usage
1. Open a terminal.
2. Navigate to the directory containing the script.
3. Run the script with the directory you want to check as the argument:
   ```bash
   ./find-files-without-audio.sh /path/to/directory
   ```
Replace `/path/to/directory` with the actual path where your video files are stored.

The script will recursively search through the specified directory for video files with the extensions .mp4, .avi, .mov, .mkv, and .webm. If a video file does not contain an audio track, it will be moved to a `no_audio` subdirectory within its original directory, and a message will be printed to the console.

### Note
This script does not alter the video files other than moving those without audio to a different directory. Ensure you have the necessary permissions to read and write in the directories you're working with.
