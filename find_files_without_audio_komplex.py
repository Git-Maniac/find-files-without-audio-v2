#!/usr/bin/env python3
"""Sucht Videodateien ohne Audiospur und hängt '_no_audio' an den Dateinamen an.

Mit --silent werden zusätzlich Videos erkannt, deren Audiospur zwar existiert,
aber nur Stille enthält. Sie bekommen den Suffix '_silent'.

Aufruf:
    python find_files_without_audio.py [--dry-run] [--threads=N] [--silent] [--silent-db=-60] ORDNER [ORDNER ...]
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

EXTENSIONS = {".mp4", ".avi", ".mov", ".mkv"}
SUFFIX = "_no_audio"
SILENT_SUFFIX = "_silent"
DEFAULT_WORKERS = min(8, (os.cpu_count() or 2) * 2)

DEFAULT_SILENT_DB = -60.0   # max_volume darunter = Stille (Messung: Stille -91 dB, echter Ton > -47 dB)
SHORT_VIDEO_SECONDS = 20    # bis zu dieser Dauer wird die ganze Tonspur gemessen
SAMPLE_SECONDS = 4          # Länge eines Messausschnitts bei längeren Videos
SAMPLE_POSITIONS = (0.1, 0.5, 0.9)


def find_tool(name: str, hint: str | None = None) -> str | None:
    """Sucht ein ffmpeg-Programm: 1. PATH, 2. neben 'hint', 3. rekursiv im Skriptverzeichnis."""
    found = shutil.which(name)
    if found:
        return found
    if hint:
        for ext in (".exe", ""):
            sibling = Path(hint).with_name(name + ext)
            if sibling.is_file():
                return str(sibling)
    script_dir = Path(__file__).resolve().parent
    for pattern in (name + ".exe", name):
        for candidate in script_dir.rglob(pattern):
            if candidate.is_file():
                return str(candidate)
    return None


def probe(ffprobe: str, file: Path):
    """Liefert (hat_audio, dauer_in_sekunden) oder None bei ffprobe-Fehler."""
    result = subprocess.run(
        [
            ffprobe, "-v", "error",
            "-select_streams", "a:0",
            "-show_entries", "stream=codec_name:format=duration",
            "-of", "json",
            str(file),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout or "{}")
    except ValueError:
        return None
    has_audio = bool(data.get("streams"))
    try:
        duration = float(data.get("format", {}).get("duration") or 0)
    except ValueError:
        duration = 0.0
    return has_audio, duration


_MAX_VOLUME = re.compile(r"max_volume:\s*(-inf|-?[\d.]+)\s*dB")


def max_volume(ffmpeg: str, file: Path, start=None, length=None):
    """Misst die maximale Lautstärke in dB. None, wenn nichts gemessen werden konnte."""
    cmd = [ffmpeg, "-hide_banner", "-nostats", "-nostdin", "-v", "info"]
    if start is not None:
        cmd += ["-ss", f"{start:.2f}"]  # vor -i: schnelles Springen
    if length is not None:
        cmd += ["-t", str(length)]
    cmd += ["-i", str(file), "-map", "0:a:0", "-vn", "-af", "volumedetect", "-f", "null", os.devnull]
    result = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    match = _MAX_VOLUME.search(result.stderr)
    return float(match.group(1)) if match else None


def check_silent(ffmpeg: str, file: Path, duration: float, threshold: float) -> str:
    """'silent', 'audio' oder 'unknown' für ein Video, das eine Audiospur hat."""
    if duration <= SHORT_VIDEO_SECONDS:
        volume = max_volume(ffmpeg, file)
        if volume is None:
            return "unknown"
        return "audio" if volume > threshold else "silent"

    # Stufe 1: kurze Ausschnitte; sobald einer laut genug ist, sind wir fertig
    measured = 0
    for fraction in SAMPLE_POSITIONS:
        start = max(0.0, min(duration * fraction, duration - SAMPLE_SECONDS))
        volume = max_volume(ffmpeg, file, start, SAMPLE_SECONDS)
        if volume is None:
            continue
        measured += 1
        if volume > threshold:
            return "audio"
    # Stufe 2: Verdachtsfall über die ganze Datei bestätigen (selten, daher günstig).
    # Auch wenn kein Ausschnitt messbar war (z.B. abgeschnittene Datei), wird hier gemessen.
    volume = max_volume(ffmpeg, file)
    if volume is None:
        return "unknown"
    return "audio" if volume > threshold else "silent"


def analyze(ffprobe: str, ffmpeg: str | None, file: Path, threshold: float) -> str:
    """'error', 'none' (keine Spur), 'audio', 'silent' oder 'unknown'."""
    info = probe(ffprobe, file)
    if info is None:
        return "error"
    has_audio, duration = info
    if not has_audio:
        return "none"
    if ffmpeg is None:  # ohne --silent
        return "audio"
    return check_silent(ffmpeg, file, duration, threshold)


def show_status(text: str) -> None:
    """Schreibt eine Statuszeile, die von der nächsten Ausgabe überschrieben wird."""
    width = shutil.get_terminal_size((100, 20)).columns - 1
    if len(text) > width:
        text = "..." + text[-(width - 3):]  # links kürzen, damit der Dateiname sichtbar bleibt
    # direkt auf die Konsole (nicht ins Log), da die Zeile überschrieben wird
    sys.__stdout__.write("\r" + text.ljust(width))
    sys.__stdout__.flush()


def log(text: str, err: bool = False) -> None:
    """Gibt eine feste Zeile aus und löscht dabei die Statuszeile."""
    width = shutil.get_terminal_size((100, 20)).columns - 1
    sys.__stdout__.write("\r" + " " * width + "\r")
    print(text, file=sys.stderr if err else sys.stdout, flush=True)


def format_duration(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class Tee:
    """Schreibt in den Konsolen-Stream und zusätzlich in die Log-Datei."""

    def __init__(self, stream, logfile):
        self.stream = stream
        self.logfile = logfile

    def write(self, text):
        self.stream.write(text)
        self.logfile.write(text)
        self.logfile.flush()
        return len(text)

    def flush(self):
        self.stream.flush()
        self.logfile.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


def setup_logging() -> Path:
    script = Path(__file__).resolve()
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    log_path = script.with_name(f"{script.stem}_{stamp}.log")
    logfile = open(log_path, "w", encoding="utf-8")
    sys.stdout = Tee(sys.__stdout__, logfile)
    sys.stderr = Tee(sys.__stderr__, logfile)
    return log_path


def parse_args():
    workers = DEFAULT_WORKERS
    silent = False
    dry_run = False
    threshold = DEFAULT_SILENT_DB
    paths = []
    for a in sys.argv[1:]:
        try:
            if a.startswith("--threads="):
                workers = max(1, int(a.split("=", 1)[1]))
            elif a == "--dry-run":
                dry_run = True
            elif a == "--silent":
                silent = True
            elif a.startswith("--silent-db="):
                threshold = float(a.split("=", 1)[1])
                silent = True
            elif a.startswith("--"):
                sys.exit(f"Unbekannte Option: {a}")
            else:
                paths.append(a)
        except ValueError:
            sys.exit(f"Ungültiger Wert: {a}")
    return workers, silent, threshold, dry_run, paths or ["."]


def main() -> None:
    log_path = setup_logging()
    print(f"Log-Datei: {log_path}")
    print(f"Start:     {datetime.now():%Y-%m-%d %H:%M:%S}")
    print(f"Aufruf:    {' '.join(sys.argv)}")
    print()

    workers, silent, threshold, dry_run, args = parse_args()
    search_dirs = [Path(a) for a in args]
    for d in search_dirs:
        if not d.is_dir():
            sys.exit(f"Verzeichnis nicht gefunden: {d}")

    ffprobe = find_tool("ffprobe")
    if not ffprobe:
        sys.exit("ffprobe nicht gefunden (weder im PATH noch unter "
                 + str(Path(__file__).resolve().parent) + ")")
    ffmpeg = None
    if silent:
        ffmpeg = find_tool("ffmpeg", hint=ffprobe)
        if not ffmpeg:
            sys.exit("--silent braucht ffmpeg, es wurde aber keines gefunden.")

    print("Quellordner:")
    for d in search_dirs:
        print(f"  {d.resolve()}")
    print(f"ffprobe:     {ffprobe}")
    if silent:
        print(f"ffmpeg:      {ffmpeg}")
        print(f"Stille-Erkennung: an (max_volume <= {threshold:g} dB -> '{SILENT_SUFFIX}')")
    print(f"Threads:     {workers}")
    if dry_run:
        print("*** DRY-RUN: es wird nichts umbenannt ***")
    print("Suche Videodateien ...")

    all_videos = []
    seen = set()
    for d in search_dirs:
        for p in d.rglob("*"):
            if p.is_file() and p.suffix.lower() in EXTENSIONS:
                key = p.resolve()
                if key not in seen:  # Dateien in überlappenden Ordnern nur einmal
                    seen.add(key)
                    all_videos.append(p.absolute())
    files = [p for p in all_videos
             if not p.stem.endswith(SUFFIX) and not p.stem.endswith(SILENT_SUFFIX)]
    already_marked = len(all_videos) - len(files)
    total = len(files)
    print(f"{len(all_videos)} Videos gefunden, {already_marked} bereits mit '{SUFFIX}' oder "
          f"'{SILENT_SUFFIX}' markiert (werden übersprungen), {total} werden geprüft.\n")

    stats = {"audio": 0, "none": 0, "silent": 0, "exists": 0, "error": 0, "unknown": 0,
             "checked": 0}
    start = time.time()
    interrupted = False
    error_files = []
    unknown_files = []
    exists_files = []

    def rename_with(file: Path, suffix: str, prefix: str, label: str, key: str) -> None:
        target = file.with_name(file.stem + suffix + file.suffix)
        if target.exists():
            stats["exists"] += 1
            exists_files.append(file)
            log(f"{prefix} {label}, Ziel existiert bereits, übersprungen: {file}", err=True)
            return
        if dry_run:
            stats[key] += 1
            log(f"{prefix} {label} -> WÜRDE umbenennen: {file}  =>  {target}")
            return
        file.rename(target)
        stats[key] += 1
        log(f"{prefix} {label} -> umbenannt: {file}  =>  {target}")

    executor = ThreadPoolExecutor(max_workers=workers)
    try:
        # Prüfung läuft parallel; Umbenennen und Ausgabe nur hier im Hauptthread
        futures = {executor.submit(analyze, ffprobe, ffmpeg, f, threshold): f for f in files}
        show_status(f"[0/{total}] Prüfe ({workers} parallel) ...")
        for i, future in enumerate(as_completed(futures), start=1):
            file = futures[future]
            prefix = f"[{i}/{total}]"
            status = future.result()
            stats["checked"] += 1

            if status == "error":
                stats["error"] += 1
                error_files.append(file)
                log(f"{prefix} FEHLER (ffprobe), übersprungen: {file}", err=True)
            elif status == "unknown":
                stats["unknown"] += 1
                unknown_files.append(file)
                log(f"{prefix} Lautstärke nicht messbar, übersprungen: {file}", err=True)
            elif status == "audio":
                stats["audio"] += 1
                log(f"{prefix} Audio vorhanden:  {file}")
            elif status == "none":
                rename_with(file, SUFFIX, prefix, "Kein Audio", "none")
            else:  # silent
                rename_with(file, SILENT_SUFFIX, prefix, "Stille Tonspur", "silent")
            show_status(f"[{i}/{total}] Prüfe ({workers} parallel), zuletzt: {file}")
    except KeyboardInterrupt:
        interrupted = True
        executor.shutdown(wait=False, cancel_futures=True)
        log("\nAbgebrochen durch Benutzer.")
    finally:
        executor.shutdown(wait=True, cancel_futures=True)

    duration = time.time() - start
    log("")
    print("=" * 50)
    print("Statistik" + (" (DRY-RUN)" if dry_run else "") + (" (abgebrochen)" if interrupted else ""))
    print("=" * 50)
    print(f"Videos gefunden:                {len(all_videos)}")
    print(f"Bereits markiert (übersprungen): {already_marked}")
    print(f"Geprüft:                        {stats['checked']} von {total}")
    print(f"  mit Audio:                    {stats['audio']}")
    verb = "würde umbenannt" if dry_run else "umbenannt"
    print(f"  ohne Audio -> {verb}:".ljust(34) + str(stats['none']))
    if silent:
        print(f"  stille Spur -> {verb}:".ljust(34) + str(stats['silent']))
        print(f"  Lautstärke nicht messbar:     {stats['unknown']}")
    print(f"  Ziel existiert (übersprungen): {stats['exists']}")
    print(f"  ffprobe-Fehler:               {stats['error']}")
    print(f"Dauer:                          {format_duration(duration)}")

    if error_files:
        print()
        print("Dateien mit ffprobe-Fehler:")
        for f in error_files:
            print(f"  {f}")
    if unknown_files:
        print()
        print("Dateien, deren Lautstärke nicht gemessen werden konnte (nicht umbenannt):")
        for f in unknown_files:
            print(f"  {f}")
    if exists_files:
        print()
        print("Dateien zum Umbenennen, aber Zieldatei existiert bereits (nicht umbenannt):")
        for f in exists_files:
            print(f"  {f}")


if __name__ == "__main__":
    main()
