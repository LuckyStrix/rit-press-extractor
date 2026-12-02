"""A plain-text log of each run, next to the results (<name>_log.txt), for working out afterwards
what went wrong on another computer. It holds text read from the pages, so treat it like the
results; only the current user can read it. A log that can't be written never stops a run."""
from __future__ import annotations

import datetime as dt
import os
import platform
import subprocess
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent


def log_path(out: Path) -> Path:
    return out.with_name(out.stem + "_log.txt")


def _write(path: Path, text: str, fresh: bool = False) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if fresh else os.O_APPEND), 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", errors="replace") as f:
            f.write(text + "\n")
    except OSError as exc:
        print(f"could not write the log {path}: {exc}", file=sys.stderr, flush=True)


def _commit() -> str:
    try:
        return subprocess.run(["git", "log", "-1", "--format=%h %cd"], cwd=PROJECT_DIR, capture_output=True,
                              text=True, timeout=10).stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown (no git)"


def start(out: Path, opts, jobs: int, lang: str | None) -> None:
    """Begin this run's log (the last run's is replaced): the software and settings in use."""
    from . import ocr

    try:
        version = subprocess.run([ocr.TESSERACT, "--version"], capture_output=True, text=True)
        tesseract = (version.stdout or version.stderr).split("\n")[0].strip()
        languages = " ".join(sorted(ocr.installed_languages()))
        device = ocr._torch_device()
    except Exception as exc:
        tesseract, languages, device = f"? ({exc})", "?", "?"
    _write(log_path(out), "\n".join([
        f"run started {dt.datetime.now():%Y-%m-%d %H:%M:%S}", f"code: {_commit()}",
        f"python {platform.python_version()} on {platform.platform()}",
        f"tesseract: {tesseract} at {ocr.TESSERACT}", f"tesseract --list-langs: {languages}",
        f"neural engines run on: {device}; jobs {jobs}; language {lang or 'detected'}", f"options: {opts}"]), fresh=True)


def folder(out: Path, name: str, pages: list, result) -> None:
    """What the folder pass saw and decided: each page, the lists as read, and each release."""
    used = set(result.list_pages)
    lines = [f"\n==== folder {name}: {len(pages)} page(s) ====", f"summary: {result.summary}", "\n-- pages --"]
    for p in pages:
        r, s = p.result, p.result.signals
        kind = "FAILED" if r.failed else "list" if (p.file, p.page) in used else \
            "read as a list, used as a release" if r.list_lines is not None else "release page"
        cues = " ".join(k for k in ("starts", "cont", "more", "end") if getattr(s, k))
        lines.append(f"{p.file} p{p.page}: {kind} [{cues}]")
        if r.trace:
            lines += ["    " + t for t in r.trace.rstrip().split("\n")]
    for p in pages:
        if (p.file, p.page) in used:
            lines.append(f"\n-- list {p.file} p{p.page} as read (x, y, text; lowest confidence) --")
            lines += [f"x{ln.box[0]:5} y{ln.box[1]:5}  {ln.text}  ({min(w.conf for w in ln.words):.0f})"
                      for ln in p.result.list_lines if ln.words]
    if result.entries:
        lines.append("\n-- list entries --")
        lines += [f"{e.date} | {e.subject} | printed {e.printed!r} | {' | '.join(e.flags)}" for e in result.entries]
    lines.append("\n-- releases, in scan order --")
    lines += [f"{r.pages}: {r.release_date or '-'} | {r.first_five_words or '-'} | subject {r.subject or '-'!r} "
              f"({r.subject_match or 'no list'}, verified {r.subject_verified or '-'}) | {r.review_reasons}"
              for r in result.rows]
    lines.append("\n-- entries no release took --")
    lines += [f"{e.date} | {e.subject}" for e in result.unmatched]
    _write(log_path(out), "\n".join(lines))
