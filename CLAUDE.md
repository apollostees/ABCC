# CLAUDE.md

ABCC merges AAX-CONVERT (`~/code/AAX-CONVERT`, .aax → MP3) and AB-CLEANER (`~/code/AB-CLEANER`, Whisper-based profanity silencing) into one PySide6 app, shipped as a PyInstaller `.app`. It deliberately has **no Gradio/web UI, no server/watchdog, and no `.command` launcher**. Don't reintroduce them.

## Files

| File | Role |
|---|---|
| `abcc.py` | Entry point. No args → GUI. `--worker aax\|clean <args>` → runs the matching CLI's `main()`. Also fixes `PATH` for Finder launches. |
| `abcc_gui.py` | Qt window: `QTabWidget` (Convert AAX / Clean Audio) + shared progress log, status, Cancel, Reveal. |
| `aax_convert.py` | Copied from AAX-CONVERT. Only change: prints `@@OUTPUT\t<path>` after each converted file. |
| `ab_cleaner.py` | Copied unchanged from AB-CLEANER. |
| `profanity_wordlist.txt`, `assets/icon.png` | Bundled resources (icon from AB-CLEANER's favicon). |
| `abcc.spec`, `build_app.sh` | PyInstaller spec and build script → `./ABCC.app`. |

## Key design points

- **Jobs run as subprocesses of the app itself** (`worker_command()`): frozen → `[sys.executable, "--worker", kind, ...]`; from source → `[python, -u, abcc.py, "--worker", ...]`. This is why the frozen `sys.executable` problem doesn't bite. The worker path never imports Qt, so it shows no Dock icon.
- `JobWorker(QThread)` starts the child with `start_new_session=True`; Cancel/close calls `os.killpg` (SIGTERM, then SIGKILL after 5s on close), so ffmpeg/Whisper grandchildren die too.
- Keep the **`self._worker.wait()` before `self._worker = None`** ordering in `_on_job_finished`. Without it you get the QThread-destroyed-while-running SIGABRT documented in AAX-CONVERT's CLAUDE.md.
- **Chaining:** lines starting with `@@OUTPUT\t` are hidden from the log and collected. After a successful convert with the chain box ticked, each output is queued as a clean job using the Clean tab's settings. `ab_cleaner` exits 0 without writing a file when nothing is flagged; the GUI reports that as "no profanity found", not failure.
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
