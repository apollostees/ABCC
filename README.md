# ABCC — Audiobook Convert & Clean

A native macOS app that combines **AAX-CONVERT** and **AB-CLEANER**:

- **Convert AAX:** decrypts Audible `.aax` files to MP3, keeping metadata and cover art and adding accurate chapter markers from Audible.
- **Clean Audio:** transcribes audio with Whisper and silences profanity, leaving the rest of the audio untouched.
- **Chain them:** tick *"Then clean profanity from each converted MP3"* on the Convert tab to do both in one run.

No browser, no server, no `.command` launcher. Double-click `ABCC.app`.

## Requirements

- macOS, Python 3.10+ (to build)
- `brew install ffmpeg`
- Audible activation bytes (enter them on the Convert tab and click **Save**; shared with AAX-CONVERT via `~/.aax_convert.json`)
- Optional: [audible-cli](https://github.com/mkb79/audible-cli), logged in, for accurate chapters. Without it, conversion falls back to the AAX's embedded chapters.

## Build

```bash
bash build_app.sh            # creates .venv, installs deps, builds ./ABCC.app (~780 MB, a few minutes)
bash build_app.sh --install  # same, then copies it to /Applications
```

The `.app` is a frozen snapshot, so rebuild it after any code change.

## Using it

**Convert AAX:** pick one or more `.aax` files or a folder, choose a bitrate and an optional output folder, then **Preview Info** (metadata only, no conversion) or **Convert**. Output is `Author - Title.mp3`.

**Clean Audio:** pick an audio file (mp3, m4a, aac, wav, flac, ogg, opus) and set:
- Whisper model (default `medium.en`) and language
- silence padding
- extra words
- a custom or bundled word list
- *Disable built-in word list*
- *Save report file*

Output is `<name>-clean.<ext>`. Transcripts are cached as `<name>.transcript.json` in the output folder, so re-runs are fast.

Only one job runs at a time. **Cancel** stops the job and its ffmpeg/Whisper processes. Closing the window also stops any running job. The Mac is kept awake (`caffeinate -dim`) only while a job runs.

**First launch:** macOS asks for permission to read Desktop/Documents/Downloads the first time you use files there. Click **Allow**. Because the app is ad-hoc signed, a rebuild may ask again.

Logs are written to `~/Library/Logs/ABCC/abcc.log`.

## Command line (no GUI)

```bash
.venv/bin/python abcc.py --worker aax   book.aax --info          # same flags as aax_convert.py
.venv/bin/python abcc.py --worker clean book.mp3 --report        # same flags as ab_cleaner.py
ABCC.app/Contents/MacOS/ABCC --worker clean book.mp3              # works from the bundle too
```

`aax_convert.py` and `ab_cleaner.py` can also still be run directly. See the AAX-CONVERT and AB-CLEANER READMEs for every flag.
