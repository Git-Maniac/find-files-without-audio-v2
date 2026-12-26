#!/usr/bin/env python3
"""
Finds videos without sound and marks them in the file name.

  - Video has NO audio track   -> "video.mp4" becomes "video_no_audio.mp4"
  - Audio track is only SILENT -> "video.mp4" becomes "video_silent.mp4"   (only with --silent)

Usage (in a command prompt or PowerShell):

    python find_files_without_audio.py FOLDER [FOLDER ...]

Options:
    --dry-run      Only show what WOULD happen. Nothing is renamed.
    --silent       Also check whether the audio track really contains sound (slower).
    --threads=N    How many videos are checked at the same time (default: 8).

Example:
    python find_files_without_audio.py --dry-run --silent "D:\\Videos"
"""

import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path


# ======================================================================
# 1. Settings - you can change things here
# ======================================================================

# These file extensions count as video. Everything else (jpg, gif, ...) is ignored.
VIDEO_EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv", ".webm"}

# This is what we append to the file name.
SUFFIX_NO_AUDIO = "_no_audio"
SUFFIX_SILENT = "_silent"

# Anything that is quieter than this value (in dB) counts as "silent".
# 0 dB is very loud, -91 dB is digital silence. Real sound is usually above -45 dB.
SILENCE_THRESHOLD_DB = -60.0

# How many videos are checked at the same time. More threads = faster.
THREADS = 8


# ======================================================================
# 2. Read the command line
# ======================================================================
# sys.argv is the list of everything typed after "python find_files_without_audio.py".
# Anything starting with "--" is an option, everything else is a folder.

dry_run = False          # True = do not really rename anything
check_silence = False    # True = also check audio tracks for silence
folders = []

for argument in sys.argv[1:]:   # [1:] = without the script name itself
    if argument == "--dry-run":
        dry_run = True
    elif argument == "--silent":
        check_silence = True
    elif argument.startswith("--threads="):
        value = argument.split("=")[1]          # "--threads=4" -> "4"
        # Only accept whole numbers from 1 upwards ("abc", "0" and "-2" are rejected).
        if not value.isdigit() or int(value) < 1:
            sys.exit(f"--threads must be a whole number of 1 or more, but got: {value!r}")
        THREADS = int(value)                    # text "4" -> number 4
    elif argument.startswith("--"):
        sys.exit(f"Unknown option: {argument}")
    else:
        folders.append(Path(argument))

# If no folder was given, we use the current folder (".").
if not folders:
    folders = [Path(".")]

# We check right away that all folders exist - BEFORE anything gets renamed.
for folder in folders:
    if not folder.is_dir():
        sys.exit(f"Folder not found: {folder}")


# ======================================================================
# 3. Prepare the log file
# ======================================================================
# Everything we print on the screen is also written to a file.
# It lives in the folder of this script and has the date and time in its name,
# so every run gets its own file.

script_path = Path(__file__).resolve()                        # full path of this script
timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")      # e.g. 2026-12-06_19-30-00
log_path = script_path.with_name(f"{script_path.stem}_{timestamp}.log")
log_file = open(log_path, "w", encoding="utf-8")


def output(text=""):
    """Shows the text on the screen AND writes it to the log file."""
    print(text, flush=True)
    log_file.write(text + "\n")
    log_file.flush()   # save immediately so nothing is missing if the script is aborted


# ======================================================================
# 4. Find ffprobe and ffmpeg
# ======================================================================
# ffprobe reads the "profile" data of a video (e.g. which audio tracks it has).
# We only need ffmpeg for --silent, to measure the volume.


def find_program(name):
    """Looks for a program: first in the PATH, then in the folder where this script lives."""
    found = shutil.which(name)              # is it in the PATH?
    if found:
        return found
    for file_name in (name + ".exe", name):     # Windows name first, then Linux/macOS name
        for candidate in script_path.parent.rglob(file_name):   # rglob = also searches subfolders
            if candidate.is_file():
                return str(candidate)       # take the first match
    return None                             # nothing found


ffprobe_path = find_program("ffprobe")
if ffprobe_path is None:
    sys.exit("ffprobe was not found (neither in the PATH nor in the script folder).")
ffprobe: str = ffprobe_path     # from here on it is certainly a text, never None

ffmpeg_path = find_program("ffmpeg")
if check_silence and ffmpeg_path is None:
    sys.exit("--silent needs ffmpeg, but it was not found.")
# Without --silent ffmpeg is never started, so the fallback name is never used.
ffmpeg: str = ffmpeg_path or "ffmpeg"


# ======================================================================
# 5. Checking a single video
# ======================================================================
# First a small helper that measures how loud a video is.


def measure_loudness(video, options_before_input):
    """Returns the loudest moment of the first audio track in dB, or None if not measurable.

    options_before_input can limit the part that is measured, e.g. ["-ss", "5", "-t", "4"]
    = "jump to second 5 and look at 4 seconds". An empty list [] measures everything.
    (These options must stand BEFORE "-i", then ffmpeg jumps there directly, which is fast.)
    """
    # ffmpeg plays the sound inaudibly ("-f null") and measures the volume while doing so
    # ("volumedetect"). "-vn" drops the picture, "-map 0:a:0" takes the first audio track.
    # ffmpeg writes its results to its error output (stderr).
    result = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-nostdin", "-v", "info"]
        + options_before_input
        + ["-i", str(video), "-map", "0:a:0", "-vn",
           "-af", "volumedetect", "-f", "null", os.devnull],
        capture_output=True, text=True, errors="replace",
    )

    # We look for the line "max_volume: -12.3 dB" and pull out the number.
    # max_volume = the loudest moment of the measured part.
    match = re.search(r"max_volume:\s*(-inf|-?[\d.]+)\s*dB", result.stderr)
    if match is None:
        return None

    return float(match.group(1))   # text "-12.3" -> number -12.3


# Now the check of one video.
#
# This function receives ONE video and returns one word:
#   "error"    - ffprobe could not read the file (broken?)
#   "no_audio" - the video has no audio track
#   "silent"   - there is an audio track, but it is silent
#   "audio"    - the video has real sound
#   "unknown"  - the volume could not be measured
#
# It lives in its own function so that we can start it for many videos
# at the same time (in parallel).


def check_video(video):
    # --- Step 1: Is there an audio track at all? ---
    # "-select_streams a" = only show audio tracks (a = audio).
    # If the video has one, ffprobe prints something (e.g. "audio"), otherwise nothing.
    result = subprocess.run(
        [ffprobe, "-v", "error", "-select_streams", "a",
         "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(video)],
        capture_output=True, text=True,
    )

    # Return code 0 = all good. Anything else = ffprobe could not read the file.
    # This is important: without this check, broken files would count as "no sound"!
    if result.returncode != 0:
        return "error"

    if result.stdout.strip() == "":
        return "no_audio"

    # --- Step 2 (only with --silent): Is the audio track really not silent? ---
    if not check_silence:
        return "audio"

    # Quick test: measure only 4 seconds, starting at second 5 (very fast).
    # If that piece is loud enough, the video has sound and we are done.
    # If the video is shorter than 5 seconds there is nothing to measure here (None),
    # so we simply continue with the full test below.
    quick_loudness = measure_loudness(video, ["-ss", "5", "-t", "4"])
    if quick_loudness is not None and quick_loudness > SILENCE_THRESHOLD_DB:
        return "audio"

    # Full test: measure the whole video. This is slower, but we only get here
    # for silent videos (and very short ones), which are rare.
    full_loudness = measure_loudness(video, [])
    if full_loudness is None:
        return "unknown"
    if full_loudness > SILENCE_THRESHOLD_DB:
        return "audio"
    return "silent"


# ======================================================================
# 6. Collect all videos
# ======================================================================

output(f"Log file:  {log_path}")
output(f"Start:     {datetime.now():%Y-%m-%d %H:%M:%S}")
output(f"Command:   {' '.join(sys.argv)}")
if dry_run:
    output("*** DRY RUN: nothing will be renamed! ***")
if check_silence:
    output(f"Silence detection on (quieter than {SILENCE_THRESHOLD_DB:g} dB = silent)")
output(f"Threads:   {THREADS}")
output()
output("Searching for videos ...")

all_videos = []      # all videos found
seen = set()         # remembers files already found (in case folders overlap)

for folder in folders:
    for file in folder.rglob("*"):      # rglob("*") = everything, including all subfolders
        is_video = file.is_file() and file.suffix.lower() in VIDEO_EXTENSIONS
        if not is_video:
            continue                    # not a video file -> next one
        full_path = file.resolve()
        if full_path in seen:
            continue                    # we already had this file
        seen.add(full_path)
        all_videos.append(full_path)

# We skip videos that we have already marked earlier.
# file.stem is the name without extension: for "film_silent.mp4" that is "film_silent".
videos = []
for file in all_videos:
    if file.stem.endswith(SUFFIX_NO_AUDIO) or file.stem.endswith(SUFFIX_SILENT):
        continue
    videos.append(file)

already_marked = len(all_videos) - len(videos)
output(f"{len(all_videos)} videos found, {already_marked} already marked "
       f"(skipped), {len(videos)} will be checked.")
output()


# ======================================================================
# 7. Check and rename
# ======================================================================

# Counters for the statistics at the end.
counts = {"audio": 0, "no_audio": 0, "silent": 0, "error": 0, "unknown": 0, "exists": 0}

# Lists of the problem cases, which we show again at the end.
error_list = []
unknown_list = []
exists_list = []

start_time = time.time()

# The check (ffprobe/ffmpeg) takes a moment per video. So that not every video has to
# wait in line, we check several at the same time (THREADS of them).
# "pool.map" starts the checks and returns the results in the order of the video
# list. We do the renaming afterwards in the loop, one after the other.
with ThreadPoolExecutor(max_workers=THREADS) as pool:
    results = pool.map(check_video, videos)

    # zip(videos, results) puts each video next to its result.
    # enumerate(..., start=1) adds a counter: 1, 2, 3, ...
    for number, (file, status) in enumerate(zip(videos, results), start=1):
        progress = f"[{number}/{len(videos)}]"

        # ---- Cases in which we rename NOTHING ----
        if status == "error":
            counts["error"] += 1
            error_list.append(file)
            output(f"{progress} ERROR, file not readable: {file}")
            continue    # "continue" = jump to the next video

        if status == "unknown":
            counts["unknown"] += 1
            unknown_list.append(file)
            output(f"{progress} Volume could not be measured, skipped: {file}")
            continue

        if status == "audio":
            counts["audio"] += 1
            output(f"{progress} Has sound: {file}")
            continue

        # ---- From here on the video has no (real) sound: it gets renamed ----
        if status == "no_audio":
            suffix = SUFFIX_NO_AUDIO
        else:
            suffix = SUFFIX_SILENT

        # New name: name + suffix + extension, e.g. "film" + "_no_audio" + ".mp4".
        new_path = file.with_name(file.stem + suffix + file.suffix)

        # If the new name already exists, we would overwrite another file.
        # We prevent that and remember the file for the list at the end.
        if new_path.exists():
            counts["exists"] += 1
            exists_list.append(file)
            output(f"{progress} New name already exists, skipped: {file}")
            continue

        counts[status] += 1
        if dry_run:
            output(f"{progress} WOULD rename: {file}  =>  {new_path}")
        else:
            file.rename(new_path)    # this is where the real renaming happens
            output(f"{progress} Renamed: {file}  =>  {new_path}")


# ======================================================================
# 8. Statistics at the end
# ======================================================================

duration = int(time.time() - start_time)
minutes, seconds = divmod(duration, 60)   # divmod(125, 60) -> (2, 5) = 2 min 5 sec

output()
output("=" * 50)
output("Statistics" + (" (DRY RUN)" if dry_run else ""))
output("=" * 50)
output(f"Videos found:                 {len(all_videos)}")
output(f"Already marked (skipped):     {already_marked}")
output(f"Checked:                      {len(videos)}")
output(f"  with sound:                 {counts['audio']}")
output(f"  no audio track ({SUFFIX_NO_AUDIO}): {counts['no_audio']}")
if check_silence:
    output(f"  silent track ({SUFFIX_SILENT}):    {counts['silent']}")
    output(f"  volume not measurable:      {counts['unknown']}")
output(f"  new name already exists:    {counts['exists']}")
output(f"  file not readable:          {counts['error']}")
output(f"Duration:                     {minutes:02d}:{seconds:02d}")

# Problem cases once more as a list, so they are easy to find.
for title, problem_list in [
    ("Files that were not readable (broken?):", error_list),
    ("Files whose volume could not be measured:", unknown_list),
    ("Files where the new name already exists:", exists_list),
]:
    if problem_list:
        output()
        output(title)
        for file in problem_list:
            output(f"  {file}")

log_file.close()
