"""
Progress reporting shared by aax_convert.py and ab_cleaner.py.

When run by the ABCC GUI (env ABCC_GUI=1), stage() prints machine-readable
lines the GUI turns into its progress ring:

    @@PROGRESS <tab> stage <tab> percent|-1 <tab> eta_seconds|-1 <tab> "i/n"|""

percent -1 means "no percentage for this stage" (the ring spins instead).
Outside the GUI, stage() prints nothing, so the CLIs look as they always did.
"""

import os
import subprocess
import sys
import tempfile
import time

ENABLED = os.environ.get("ABCC_GUI") == "1"
MARKER = "@@PROGRESS\t"

_item = ""


def set_item(i: int, n: int) -> None:
    """Record which file of a batch is being processed (shown as 'i of n')."""
    global _item
    _item = f"{i}/{n}" if n > 1 else ""


def stage(name: str, pct: float | None = None, eta: float | None = None, out=None) -> None:
    if not ENABLED:
        return
    out = out or sys.stdout
    p = -1 if pct is None else round(max(0.0, min(pct, 100.0)), 1)
    e = -1 if eta is None else int(eta)
    out.write(f"{MARKER}{name}\t{p}\t{e}\t{_item}\n")
    out.flush()


def fmt_eta(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m {s:02d}s"


def run_ffmpeg(cmd: list[str], total_seconds: float, name: str) -> tuple[int, str]:
    """Run an ffmpeg command while reporting how far through the audio it is.

    Adds `-progress pipe:1` so ffmpeg reports its position on stdout; stderr
    goes to a temp file (not a pipe, so a chatty ffmpeg can't fill the pipe
    and deadlock). Prints a human-readable line every 10% for the CLI, and
    @@PROGRESS markers for the GUI. Returns (returncode, stderr text).
    """
    full = [cmd[0], "-nostats", "-progress", "pipe:1", *cmd[1:]]
    start = time.time()
    last_pct, next_print = -1.0, 10.0
    stage(name, 0.0 if total_seconds else None)
    with tempfile.TemporaryFile(mode="w+") as err:
        proc = subprocess.Popen(full, stdout=subprocess.PIPE, stderr=err, text=True)
        for line in proc.stdout:
            if not total_seconds or not line.startswith("out_time_us="):
                continue
            try:
                pos = int(line.split("=", 1)[1]) / 1_000_000
            except ValueError:          # "N/A" before the first frame
                continue
            pct = min(pos / total_seconds * 100, 100.0)
            elapsed = time.time() - start
            eta = elapsed / pos * max(total_seconds - pos, 0) if pos > 0 else None
            if pct - last_pct >= 0.2:
                stage(name, pct, eta)
                last_pct = pct
            if pct >= next_print:
                print(f"    └─ {pct:5.1f}%" + (f"  ·  ETA ~{fmt_eta(eta)}" if eta is not None else ""),
                      flush=True)
                next_print = (int(pct) // 10 + 1) * 10
        proc.wait()
        err.seek(0)
        return proc.returncode, err.read()
