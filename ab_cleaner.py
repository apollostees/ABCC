#!/usr/bin/env python3
"""
AB-CLEANER
Transcribes an audiobook with OpenAI Whisper, detects profanity by timestamp,
and uses ffmpeg to silence those segments in the output file.

Usage:
  python3 ab_cleaner.py book.mp3
  python3 ab_cleaner.py book.mp3 --model small --padding 0.15
  python3 ab_cleaner.py book.mp3 --words "damn,hell" --report
  python3 ab_cleaner.py book.mp3 --no-defaults --words "myword" --report
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from datetime import timedelta

import progress

# Ensure Homebrew binaries are on PATH for all subprocesses (including Whisper's
# internal ffmpeg calls), since .app launchers inherit a minimal shell environment.
for _brew_bin in ('/opt/homebrew/bin', '/usr/local/bin'):
    if _brew_bin not in os.environ.get('PATH', ''):
        os.environ['PATH'] = _brew_bin + ':' + os.environ.get('PATH', '')

def _find_bin(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for candidate in [f'/opt/homebrew/bin/{name}', f'/usr/local/bin/{name}']:
        if Path(candidate).is_file():
            return candidate
    return name

FFMPEG  = _find_bin('ffmpeg')
FFPROBE = _find_bin('ffprobe')

# ── Codec flags per output format ─────────────────────────────────────────────

CODEC_FLAGS: dict[str, list[str]] = {
    '.mp3':  ['-c:a', 'libmp3lame', '-q:a', '2'],
    '.m4a':  ['-c:a', 'aac', '-b:a', '256k'],
    '.aac':  ['-c:a', 'aac', '-b:a', '256k'],
    '.wav':  ['-c:a', 'pcm_s16le'],
    '.flac': ['-c:a', 'flac'],
    '.ogg':  ['-c:a', 'libvorbis', '-q:a', '6'],
    '.opus': ['-c:a', 'libopus', '-b:a', '128k'],
}

# ── Helpers ───────────────────────────────────────────────────────────────────

def fmt_time(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds - int(seconds)) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def check_ffmpeg() -> None:
    try:
        subprocess.run([FFMPEG, '-version'], capture_output=True, check=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        print("ERROR: ffmpeg not found.  Install with:  brew install ffmpeg")
        sys.exit(1)


# ── Transcription progress helpers ───────────────────────────────────────────

def _audio_duration(path: Path) -> float | None:
    try:
        r = subprocess.run(
            [FFPROBE, '-v', 'quiet', '-show_entries', 'format=duration',
             '-of', 'csv=p=0', str(path)],
            capture_output=True, text=True, timeout=10,
        )
        v = r.stdout.strip()
        return float(v) if v else None
    except Exception:
        return None

_SEG_RE = re.compile(r'^\[(\d+:\d{2}(?::\d{2})?\.\d{3}) -->')

def _parse_ts(ts: str) -> float:
    parts = ts.split(':')
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])

class _ProgressWriter:
    """Wraps sys.stdout during Whisper transcription to append ETA after each segment line."""
    def __init__(self, duration: float, start: float, inner):
        self.duration = duration
        self.start    = start
        self.inner    = inner
        self._buf     = ''

    def write(self, s: str) -> int:
        self.inner.write(s)
        self._buf += s
        if '\n' in self._buf:
            *complete, self._buf = self._buf.split('\n')
            for line in complete:
                m = _SEG_RE.match(line.lstrip())
                if m and self.duration:
                    pos     = _parse_ts(m.group(1))
                    elapsed = time.time() - self.start
                    pct     = min(pos / self.duration * 100, 100)
                    if elapsed > 0 and pos > 0:
                        eta      = elapsed / pos * max(self.duration - pos, 0)
                        progress.stage('Transcribing', pct, eta, out=self.inner)
                        mm, ss   = divmod(int(eta), 60)
                        self.inner.write(f'    └─ {pct:5.1f}%  ·  ETA ~{mm}m {ss:02d}s\n')
            self.inner.flush()
        return len(s)

    def flush(self):
        self.inner.flush()

    def fileno(self):
        return self.inner.fileno()


# ── Step 1: Transcribe ────────────────────────────────────────────────────────

ENGINES = ('auto', 'mlx', 'torch')


def resolve_engine(engine: str) -> str:
    """'mlx' = mlx-whisper on the Apple Silicon GPU; 'torch' = openai-whisper on
    the CPU. 'auto' picks mlx when it's installed and usable, else torch."""
    if engine != 'auto':
        return engine
    import platform
    if sys.platform == 'darwin' and platform.machine() == 'arm64':
        try:
            import mlx_whisper  # noqa: F401
            return 'mlx'
        except ImportError:
            pass
    return 'torch'


def mlx_repo(model_name: str) -> str:
    return f"mlx-community/whisper-{model_name}-mlx"


def transcribe(audio_path: Path, model_name: str, language: str, cache_path: Path,
               engine: str = 'auto') -> dict:
    if cache_path.exists():
        print(f"  Cached transcript found: {cache_path.name}")
        print(f"  Delete it to force a fresh transcription.")
        with open(cache_path) as f:
            return json.load(f)

    engine = resolve_engine(engine)
    try:
        if engine == 'mlx':
            import mlx.core as mx
            import mlx_whisper
            from mlx_whisper.transcribe import ModelHolder
        else:
            import whisper
    except ImportError:
        pkg = 'mlx-whisper' if engine == 'mlx' else 'openai-whisper'
        print(f"ERROR: {pkg} not installed.  Run: pip install {pkg}")
        sys.exit(1)

    duration = _audio_duration(audio_path)
    if duration:
        h, rem = divmod(int(duration), 3600)
        m, s   = divmod(rem, 60)
        dur_str = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
        print(f"  Audio duration: {dur_str}")

    where = 'GPU (MLX)' if engine == 'mlx' else 'CPU'
    print(f"  Loading Whisper model '{model_name}' on {where}…  (first run downloads the model weights)")
    progress.stage('Loading Whisper model')
    if engine == 'mlx':
        # Load (and on first use download) now, so the stage above is accurate;
        # mlx_whisper.transcribe() reuses the model held here.
        ModelHolder.get_model(mlx_repo(model_name), mx.float16)
    else:
        model = whisper.load_model(model_name)
    progress.stage('Transcribing', 0.0 if duration else None)

    print(f"  Transcribing {audio_path.name}…")
    start      = time.time()
    old_stdout = sys.stdout
    sys.stdout = _ProgressWriter(duration or 0.0, start, old_stdout)
    try:
        lang = language if language != 'auto' else None
        if engine == 'mlx':
            result = mlx_whisper.transcribe(
                str(audio_path),
                path_or_hf_repo=mlx_repo(model_name),
                word_timestamps=True,
                language=lang,
                verbose=True,
            )
        else:
            result = model.transcribe(
                str(audio_path),
                word_timestamps=True,
                language=lang,
                verbose=True,
                fp16=False,   # avoids fp16 warnings on CPU
            )
    finally:
        sys.stdout = old_stdout

    elapsed  = time.time() - start
    mm, ss   = divmod(int(elapsed), 60)
    print(f"  Transcription complete in {mm}m {ss:02d}s.")

    # Whisper returns numpy scalars — convert to plain Python types for JSON
    def _to_python(obj):
        try:
            import numpy as np
            if isinstance(obj, np.floating):
                return float(obj)
            if isinstance(obj, np.integer):
                return int(obj)
            if isinstance(obj, np.ndarray):
                return obj.tolist()
        except ImportError:
            pass
        raise TypeError(f"Not serializable: {type(obj)}")

    with open(cache_path, 'w') as f:
        json.dump(result, f, indent=2, default=_to_python)
    print(f"  Transcript cached: {cache_path.name}")
    return json.loads(json.dumps(result, default=_to_python))


# ── Step 2: Detect profanity ──────────────────────────────────────────────────

def build_checker(custom_words: list[str], no_defaults: bool):
    """Return a callable check(word) -> bool."""
    try:
        from better_profanity import Profanity, profanity as _default_bp
    except ImportError:
        print("ERROR: better-profanity not installed.")
        print("  Run: pip3 install better-profanity --break-system-packages")
        sys.exit(1)

    if no_defaults:
        bp = Profanity(custom_words)
    else:
        bp = _default_bp
        bp.load_censor_words()
        if custom_words:
            bp.add_censor_words(custom_words)

    # Also keep a plain set for exact-match fallback (strips punctuation)
    exact = {w.lower() for w in custom_words}

    def check(word: str) -> bool:
        clean = word.strip().rstrip("'s,.!?;:")
        return bp.contains_profanity(clean) or clean.lower() in exact

    return check


def find_hits(result: dict, check, padding: float) -> list[dict]:
    hits = []
    for segment in result.get('segments', []):
        for w in segment.get('words', []):
            raw   = w.get('word', '').strip()
            start = w.get('start')
            end   = w.get('end')
            if not raw or start is None or end is None:
                continue
            if check(raw):
                hits.append({
                    'word':       raw,
                    'start':      float(start),
                    'end':        float(end),
                    'mute_start': max(0.0, float(start) - padding),
                    'mute_end':   float(end) + padding,
                })
    return hits


# ── Step 3: Merge overlapping mute segments ───────────────────────────────────

def merge_segments(hits: list[dict]) -> list[tuple[float, float]]:
    if not hits:
        return []
    segs = sorted((h['mute_start'], h['mute_end']) for h in hits)
    merged: list[list[float]] = [list(segs[0])]
    for s, e in segs[1:]:
        if s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


# ── Step 4: Apply silence with ffmpeg ─────────────────────────────────────────

MUTE_TERMS_PER_FILTER = 50   # well under ffmpeg's 100-term expression limit


def apply_silence(
    input_path: Path,
    output_path: Path,
    segments: list[tuple[float, float]],
) -> None:
    # ffmpeg (9.x) rejects an expression with more than 100 terms ("Cannot
    # allocate memory"), so split the mutes across a chain of volume filters,
    # each muting its own batch of segments. Together they silence the same
    # spans a single filter would.
    batch = MUTE_TERMS_PER_FILTER
    af = ','.join(
        "volume=enable='" + '+'.join(f'between(t,{s:.4f},{e:.4f})' for s, e in segments[i:i + batch]) + "':volume=0"
        for i in range(0, len(segments), batch)
    )
    codec_flags = CODEC_FLAGS.get(output_path.suffix.lower(), ['-c:a', 'libmp3lame', '-q:a', '2'])

    cmd = [
        FFMPEG, '-y',
        '-i', str(input_path),
        '-map', '0:a',
        '-map', '0:v?',
        '-af', af,
        *codec_flags,
        '-c:v', 'copy',
        '-map_metadata', '0',
        '-map_chapters', '0',
        '-id3v2_version', '3',
        str(output_path),
    ]

    returncode, stderr = progress.run_ffmpeg(cmd, _audio_duration(input_path) or 0.0, 'Muting profanity')
    if returncode != 0:
        print(f"\nffmpeg error:\n{stderr[-3000:]}")
        sys.exit(1)


# ── Step 5: Report ────────────────────────────────────────────────────────────

def write_report(
    hits: list[dict],
    segments: list[tuple[float, float]],
    input_path: Path,
    output_path: Path,
    save: bool,
) -> None:
    lines = [
        "AB-CLEANER REPORT",
        f"Input  : {input_path}",
        f"Output : {output_path}",
        "─" * 60,
        f"{len(hits)} word(s) detected  ·  {len(segments)} muted segment(s)",
        "",
    ]

    if hits:
        lines += [f"{'TIMESTAMP':<16} WORD", "─" * 40]
        for h in hits:
            lines.append(f"{fmt_time(h['start']):<16} {h['word']}")

    lines += ["", "─" * 60, "Muted segments:"]
    for s, e in segments:
        lines.append(f"  {fmt_time(s)}  →  {fmt_time(e)}  ({e - s:.3f}s)")

    text = "\n".join(lines)
    print("\n" + text)

    if save:
        rpath = output_path.with_suffix('.report.txt')
        rpath.write_text(text)
        print(f"\nReport saved: {rpath}")


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        prog='ab_cleaner',
        description='Silence profanity in audiobooks using Whisper + ffmpeg.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Whisper models (smaller = faster, larger = more accurate):\n"
            "  tiny, base, small, medium, large-v3\n"
            "  Append '.en' for English-only variants: base.en, small.en\n\n"
            "Examples:\n"
            "  python3 ab_cleaner.py book.mp3\n"
            "  python3 ab_cleaner.py book.mp3 --model medium.en --padding 0.15\n"
            "  python3 ab_cleaner.py book.mp3 --words 'damn,hell' --report\n"
            "  python3 ab_cleaner.py book.mp3 --no-defaults --words 'myword'\n"
        ),
    )

    parser.add_argument('input',
                        help='Input audio file (mp3, m4a, wav, flac, ogg, opus)')
    parser.add_argument('--output', '-o',
                        help='Output file path  (default: <input>-clean.<ext>)')
    parser.add_argument('--model', default='medium.en',
                        choices=[
                            'tiny', 'tiny.en',
                            'base', 'base.en',
                            'small', 'small.en',
                            'medium', 'medium.en',
                            'large', 'large-v2', 'large-v3',
                        ],
                        help='Whisper model size  (default: medium.en)')
    parser.add_argument('--language', default='en',
                        help='Language code or "auto"  (default: en)')
    parser.add_argument('--padding', type=float, default=0.08,
                        help='Silence padding in seconds around each word  (default: 0.08)')
    parser.add_argument('--words', '-w',
                        help='Extra words to censor, comma-separated')
    parser.add_argument('--wordlist',
                        help='Path to a plain-text file of words to censor, one per line. '
                             'Replaces the built-in list entirely (implies --no-defaults).')
    parser.add_argument('--no-defaults', action='store_true',
                        help='Disable the built-in profanity list; use only --words / --wordlist')
    parser.add_argument('--report', action='store_true',
                        help='Save a timestamped report as <output>.report.txt')
    parser.add_argument('--engine', default='auto', choices=ENGINES,
                        help='Transcription engine: mlx (Apple Silicon GPU), torch (CPU), '
                             'or auto = mlx when available  (default: auto)')
    parser.add_argument('--cache-dir',
                        help='Directory for transcript cache  (default: same folder as input)')

    args = parser.parse_args()

    # ── Resolve paths ─────────────────────────────────────────────────────────
    input_path = Path(args.input).expanduser().resolve()
    if not input_path.exists():
        print(f"ERROR: File not found: {input_path}")
        sys.exit(1)

    output_path = (
        Path(args.output).expanduser().resolve()
        if args.output
        else input_path.with_stem(input_path.stem + '-clean')
    )

    cache_dir  = Path(args.cache_dir).expanduser().resolve() if args.cache_dir else input_path.parent
    cache_path = cache_dir / f"{input_path.stem}.transcript.json"

    # ── Custom word list ──────────────────────────────────────────────────────
    custom_words: list[str] = []
    if args.words:
        custom_words += [w.strip().lower() for w in args.words.split(',') if w.strip()]
    if args.wordlist:
        wl = Path(args.wordlist).expanduser().resolve()
        if not wl.exists():
            print(f"ERROR: Word list file not found: {wl}")
            sys.exit(1)
        custom_words += [ln.strip().lower() for ln in wl.read_text().splitlines() if ln.strip()]
        args.no_defaults = True   # --wordlist replaces the built-in list

    # ── Banner ────────────────────────────────────────────────────────────────
    hr = '─' * 60
    print(f"\n{hr}")
    print(f"  AB-CLEANER")
    print(f"  Input  : {input_path.name}")
    print(f"  Output : {output_path.name}")
    print(f"  Model  : {args.model}   Padding: {args.padding}s   Language: {args.language}"
          f"   Engine: {resolve_engine(args.engine)}")
    if custom_words:
        print(f"  Extra words : {', '.join(custom_words)}")
    if args.no_defaults:
        print(f"  Built-in list: disabled")
    print(hr)

    check_ffmpeg()

    # ── 1. Transcribe ─────────────────────────────────────────────────────────
    print("\n[1/4]  Transcribing…")
    progress.stage('Preparing')
    result = transcribe(input_path, args.model, args.language, cache_path, args.engine)

    # ── 2. Detect profanity ───────────────────────────────────────────────────
    print("\n[2/4]  Detecting profanity…")
    progress.stage('Detecting profanity')
    check = build_checker(custom_words, args.no_defaults)
    hits  = find_hits(result, check, args.padding)
    print(f"       {len(hits)} word(s) flagged.")

    if not hits:
        print("\n  Nothing to mute — no output file written.")
        print(f"{hr}\n")
        sys.exit(0)

    # ── 3. Merge segments ─────────────────────────────────────────────────────
    print("\n[3/4]  Merging mute segments…")
    segments = merge_segments(hits)
    print(f"       {len(segments)} segment(s) after merging overlaps.")

    # ── 4. Apply silence ──────────────────────────────────────────────────────
    print(f"\n[4/4]  Applying silence with ffmpeg…")
    apply_silence(input_path, output_path, segments)
    print(f"       Done → {output_path}")

    # ── Report ────────────────────────────────────────────────────────────────
    write_report(hits, segments, input_path, output_path, args.report)
    print(f"\n{hr}\n")


if __name__ == '__main__':
    main()
