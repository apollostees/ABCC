# CLAUDE.md

ABCC merges AAX-CONVERT (`~/code/AAX-CONVERT`, .aax → MP3) and AB-CLEANER (`~/code/AB-CLEANER`, Whisper-based profanity silencing) into one PySide6 app, shipped as a PyInstaller `.app`. It deliberately has **no Gradio/web UI, no server/watchdog, and no `.command` launcher**. Don't reintroduce them.

## Files

| File | Role |
|---|---|
| `abcc.py` | Entry point. No args → GUI. `--worker aax\|clean <args>` → runs the matching CLI's `main()`. Also fixes `PATH` for Finder launches. |
| `abcc_gui.py` | Qt window: `QTabWidget` (Convert AAX / Clean Audio) + shared progress log, status, Cancel, Reveal. |
| `aax_convert.py` | Copied from AAX-CONVERT. Changes: prints `@@OUTPUT\t<path>` after each converted file (GUI only), and reports progress through `progress.py`. |
| `ab_cleaner.py` | Copied from AB-CLEANER. Changes: reports progress through `progress.py`; `--engine` choice (GPU/MLX or CPU); mute filter split into chained `volume` filters of ≤50 segments (`MUTE_TERMS_PER_FILTER`), because ffmpeg 9.x rejects an expression with more than 100 terms ("Cannot allocate memory"). Books with more than 100 mute segments failed at the muting step before this fix. AB-CLEANER still has the unfixed version. |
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

1. ~~**Use the Mac's GPU for transcription.**~~ Done 2026-12-05. `ab_cleaner.transcribe()` now picks an engine through `--engine auto|mlx|torch` (the GUI always uses `auto`). `auto` uses `mlx-whisper` on the Apple Silicon GPU when it's importable on darwin/arm64, otherwise `openai-whisper` on the CPU. MLX models are `mlx-community/whisper-<model>-mlx` on Hugging Face, downloaded on first use to `~/.cache/huggingface`. They're separate files from openai-whisper's `~/.cache/whisper/*.pt`.
   - **Comparison (medium.en, bundled word list, 20 min of Hyperion from 8h05m):** identical 22 flagged words and 15 mute segments. 21 of 22 start times were within 0.06s. The one outlier (+0.88s) was the CPU engine wrongly starting a word during the silence before it; MLX matched the audio. Transcription took 29s with MLX vs 3m17s on the CPU (~6.8×). The frozen app gave a byte-identical report.
   - Transcript cache format is unchanged (same `segments`/`words` structure), so caches from either engine are interchangeable.
   - torch **cannot** be dropped: `mlx-whisper` depends on it. The bundle grew from ~780 MB to ~1.0 GB.
   - `abcc.spec` collects MLX by hand (no PyInstaller hook exists): `collect_dynamic_libs("mlx")`, `lib/*.metallib` (the GPU kernels libmlx needs beside it), and `mlx_whisper` data and submodules.
2. ~~**Show progress during conversion.**~~ Done 2026-12-05: `progress.run_ffmpeg()` drives the converting stage (and the cleaner's muting pass) and feeds the progress ring.
3. **Further testing of the cleaner's accuracy: rerun old jobs and compare reports.** (added 2026-12-05) Past AB-CLEANER runs left `*-clean.report.txt` files next to the books in `~/BOOKS/*AUDIO BOOKS/`. Rerun ABCC's cleaner on the same sources and compare its report with the old one: words flagged, missed and extra, and how far apart the timestamps are. Spot-check disagreements by listening or with a loudness check of the audio, as was done for the GPU/CPU comparison above.
   - **Candidates with the original audio still present** (count = words in the old report): Hyperion 80, Children of Time 143, The Long Way to a Small, Angry Planet 142, Outland 121, The Quantum War 113, Dark Matter 66, Permutation City 42, House of Suns 23, Bobiverse 6 23, The Quantum Thief 23, Diaspora 7. Quantum Garden and Quantum Magician have reports but no source audio.
   - **Avoid Old Man's War:** its `EDIT-FILES` source mp3 is a truncated copy (only the first ~5h of 9h55m), so its old report won't line up past the cutoff.
   - **Force a fresh transcription:** old `<stem>.transcript.json` caches may sit next to the sources, and reusing one would just repeat the old transcription. Pass a separate `--cache-dir`, and also `--output` to a scratch location, so the user's existing `-clean` files and caches aren't overwritten.
   - **Old settings are unknown:** reports don't record model, word list or padding, and older AB-CLEANER runs may have used a different default model (README said `base`, later `medium.en`) or the built-in list rather than `profanity_wordlist.txt`. Expect differences from that; separate "different settings" from real misses. If a cached old transcript exists, it can show which words the old run actually saw.
   - Several books have more than 100 hits, so they also exercise the chained-mute fix in `apply_silence` on real data.
