# CLAUDE.md

ABCC merges AAX-CONVERT (`~/code/AAX-CONVERT`, .aax → MP3) and AB-CLEANER (`~/code/AB-CLEANER`, Whisper-based profanity silencing) into one PySide6 app, shipped as a PyInstaller `.app`. It deliberately has **no Gradio/web UI, no server/watchdog, and no `.command` launcher**. Don't reintroduce them.

## Files

| File | Role |
|---|---|
| `abcc.py` | Entry point. No args → GUI. `--worker aax\|clean <args>` → runs the matching CLI's `main()`. Also fixes `PATH` for Finder launches. |
| `abcc_gui.py` | Qt window: `QTabWidget` (Convert AAX / Clean Audio) + shared progress log, status, Cancel, Reveal. |
| `aax_convert.py` | Copied from AAX-CONVERT. Changes: prints `@@OUTPUT\t<path>` after each converted file (GUI only), and reports progress through `progress.py`. |
| `ab_cleaner.py` | Copied from AB-CLEANER. Only change: reports its stages and percentages through `progress.py`. |
| `progress.py` | Shared progress reporting. `stage()` sends `@@PROGRESS` lines (only when `ABCC_GUI=1`, which `JobWorker` sets). `run_ffmpeg()` runs ffmpeg with `-progress pipe:1` and reports percent and ETA. Used by both pipelines. |
| `profanity_wordlist.txt`, `assets/icon.png`, `assets/logo_dark.png` | Bundled resources. `icon.png` is the app icon. `logo_dark.png` is the dark logo drawn by `LogoWidget` in the empty space of both tabs at one fixed size (`LogoWidget.SIDE` = 200px), centered, so it stays the same size when switching tabs; its minimum size keeps the window from cropping it. `icon.png` had the corners outside its black border made transparent; `logo_dark.png` (from ABCC-black2.png) has **no background**: every tone was remapped to a shade near the panel color (38, 44, 45) and stored as a black or white overlay with alpha. That makes it look branded into the panel, with transparent background and fills, darker outlines and slightly lighter details. If the panel color changes, regenerate it with `.venv/bin/python tools/brand_logo.py assets/logo_source.png assets/logo_dark.png` after updating `PANEL` in the script, or a box will appear around it. `assets/logo_source.png` is the full-color source (ABCC-black2.png) with the leftover speech-bubble tail removed from the "no" ring by `tools/remove_tail.py`. The tail was an artifact; the ring should be a plain circle. `logo_source.png` isn't bundled into the app. Any new asset also needs an entry in `abcc.spec`'s `datas`. |
| `abcc.spec`, `build_app.sh` | PyInstaller spec and build script → `./ABCC.app`. |

## Key design points

- **Jobs run as subprocesses of the app itself** (`worker_command()`): frozen → `[sys.executable, "--worker", kind, ...]`; from source → `[python, -u, abcc.py, "--worker", ...]`. This is why the frozen `sys.executable` problem doesn't bite. The worker path never imports Qt, so it shows no Dock icon.
- `JobWorker(QThread)` starts the child with `start_new_session=True`; Cancel/close calls `os.killpg` (SIGTERM, then SIGKILL after 5s on close), so ffmpeg/Whisper grandchildren die too.
- Keep the **`self._worker.wait()` before `self._worker = None`** ordering in `_on_job_finished`. Without it you get the QThread-destroyed-while-running SIGABRT documented in AAX-CONVERT's CLAUDE.md.
- **Chaining:** lines starting with `@@OUTPUT\t` are hidden from the log and collected. After a successful convert with the chain box ticked, each output is queued as a clean job using the Clean tab's settings. `ab_cleaner` exits 0 without writing a file when nothing is flagged; the GUI reports that as "no profanity found", not failure.
- **Progress panel:** the text log is the top third (`stretch=1`) and `ProgressRing` the bottom two-thirds (`stretch=2`), shared by both tabs. The GUI hides `@@PROGRESS` lines from the log and sends them to the ring, so the log keeps only milestones. It also hides the `└─` ETA lines, which the ring now shows. Message format: `@@PROGRESS\t<stage>\t<pct or -1>\t<eta s or -1>\t<"i/n" or "">`. A pct of -1 makes the ring spin (`set_busy`). Clean jobs get their "i of n" from the GUI's own queue. Start, end, fail and cancel states reach the ring through `_set_running()` → `ring.finish()`.
- `caffeinate -dim -w <child pid>` runs per job (scope is intentional: idle-sleep only).
- `PATH` order puts `~/.local/bin` first. On this machine a broken pip-installed `/opt/homebrew/bin/audible` (Python 3.13, missing `packaging`) would otherwise shadow the working pipx `~/.local/bin/audible`, silently disabling accurate chapters.
- **Theme:** dark charcoal `#1c2122`, accent orange `#f8991c` and white. The colors live in the `C_*` constants and `STYLESHEET` at the top of `abcc_gui.py`, applied in `apply_theme()`. It uses the Fusion style plus a matching `QPalette`, because the native macOS style ignores most of the stylesheet. Orange "primary" buttons are marked with `setProperty("primary", True)`. Don't style `QComboBox::drop-down`, spin-box arrows or `QCheckBox::indicator` in the stylesheet; Fusion stops drawing their arrows and checkmarks.
- Resources resolve via `sys._MEIPASS`. Logs go to `~/Library/Logs/ABCC/abcc.log` (the bundle is read-only).
- `Info.plist` carries `NS*FolderUsageDescription` keys, so macOS prompts for Desktop/Documents/Downloads access instead of silently denying it (the failure mode of AB-CLEANER's old AppleScript `.app`). Ad-hoc signing means a rebuild can reset the grant.

## Dev / verify

```bash
.venv/bin/python abcc.py                                   # GUI from source
.venv/bin/python abcc.py --worker aax book.aax --info      # cheap AAX check (no conversion)
bash build_app.sh                                          # rebuild ABCC.app after any change
```

No test suite. Verified 2026-12-04:
- `--info` on a real AAX matched 39 Audible chapters, both from source and from the frozen bundle.
- A real clean with `small.en` on a `say`-generated clip, frozen and source.
- Headless (`QT_QPA_PLATFORM=offscreen`) GUI runs of Preview, Clean, Cancel (no orphaned processes) and the convert→clean chain (with a stubbed convert step).
- The bundle launches from `open` and shows as "ABCC" in the menu bar.

**Not yet exercised:** a full real AAX conversion through the GUI, and a chained run on a real converted book.

## Next steps

Planned work, in this order (decided 2026-12-05):

1. **Use the Mac's GPU for transcription.** `openai-whisper` runs on the CPU only on macOS (it uses CUDA or the CPU, not Apple's GPU), which makes cleaning a full book slow. Switch `ab_cleaner.transcribe()` to an Apple Silicon build such as `mlx-whisper`, which supports `word_timestamps=True`, the thing the whole mute pipeline depends on (see AB-CLEANER's CLAUDE.md on why timestamps are required).
   - Before switching, run both on the same sample and compare the flagged words and mute timestamps, so results don't change unnoticed.
   - Keep the transcript-cache JSON format compatible, or invalidate old caches deliberately.
   - Re-check that the frozen `.app` still builds and runs. MLX brings its own native libraries; check PyInstaller collects them, and whether torch can then be dropped to shrink the bundle.
2. ~~**Show progress during conversion.**~~ Done 2026-12-05: `progress.run_ffmpeg()` drives the converting stage (and the cleaner's muting pass) and feeds the progress ring.
