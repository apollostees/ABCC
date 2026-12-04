#!/usr/bin/env python3
"""
ABCC — Audiobook Convert & Clean
Combines AAX-CONVERT (Audible .aax → MP3) and AB-CLEANER (Whisper-based
profanity silencing) in one native PySide6 app.

  python3 abcc.py                         # open the GUI
  python3 abcc.py --worker aax  <args>    # run the AAX converter CLI   (same flags as aax_convert.py)
  python3 abcc.py --worker clean <args>   # run the profanity cleaner CLI (same flags as ab_cleaner.py)

The GUI runs every job by re-launching this same entry point in --worker mode
as a subprocess. That works identically from source and from the frozen
ABCC.app, where sys.executable is the app binary rather than a Python
interpreter.
"""

import multiprocessing
import os
import sys


def _extend_path() -> None:
    # Apps launched from Finder get a minimal PATH; ffmpeg/ffprobe live in
    # Homebrew and audible-cli usually in ~/.local/bin (pipx). ~/.local/bin goes
    # first, matching a typical shell PATH — a stale pip-installed `audible` in
    # /opt/homebrew/bin must not shadow the working pipx one.
    extra = [os.path.expanduser('~/.local/bin'), '/opt/homebrew/bin', '/usr/local/bin']
    parts = os.environ.get('PATH', '/usr/bin:/bin:/usr/sbin:/sbin').split(':')
    for d in reversed(extra):
        if d not in parts:
            parts.insert(0, d)
    os.environ['PATH'] = ':'.join(parts)


def _run_worker(kind: str, args: list[str]) -> None:
    # Line-buffer so the GUI sees progress as it happens (can't pass -u to a
    # frozen binary).
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
    sys.argv = [kind, *args]
    if kind == 'aax':
        import aax_convert
        aax_convert.main()
    elif kind == 'clean':
        import ab_cleaner
        ab_cleaner.main()
    else:
        print(f"ERROR: unknown worker '{kind}' (expected 'aax' or 'clean')")
        sys.exit(2)


def main() -> None:
    multiprocessing.freeze_support()
    _extend_path()
    if len(sys.argv) >= 3 and sys.argv[1] == '--worker':
        _run_worker(sys.argv[2], sys.argv[3:])
        return
    import abcc_gui
    abcc_gui.main()


if __name__ == '__main__':
    main()
