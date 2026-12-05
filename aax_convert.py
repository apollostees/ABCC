#!/usr/bin/env python3
"""
AAX-CONVERT
Converts Audible .aax files to high-quality MP3, preserving metadata and cover art.
Requires ffmpeg and your Audible activation bytes.

─── Getting your activation bytes ────────────────────────────────────────────
  Option A  audible-cli (easiest):
    pip3 install audible-cli --break-system-packages
    audible-cli activation-bytes

  Option B  rcrack rainbow tables:
    https://github.com/inAudible-NG/tables

  Your activation bytes are an 8-character hex string, e.g.  1CEB00DA
  They are the same for every .aax file on your Audible account.

─── Save your bytes so you never have to type them again ─────────────────────
  python3 aax_convert.py --save-bytes 1CEB00DA

─── Usage ────────────────────────────────────────────────────────────────────
  python3 aax_convert.py book.aax
  python3 aax_convert.py book.aax --bytes 1CEB00DA
  python3 aax_convert.py book.aax --bitrate 192k --output-dir ~/Audiobooks
  python3 aax_convert.py *.aax --output-dir ~/Audiobooks
  python3 aax_convert.py /path/to/folder/   (converts all .aax in that folder)
  python3 aax_convert.py book.aax --info     (show metadata, no conversion)
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import progress

# Ensure Homebrew binaries are on PATH for all subprocesses.
for _brew_bin in ('/opt/homebrew/bin', '/usr/local/bin'):
    if _brew_bin not in os.environ.get('PATH', ''):
        os.environ['PATH'] = _brew_bin + ':' + os.environ.get('PATH', '')

def _find_bin(name: str, extra_dirs: tuple[str, ...] = ()) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for d in extra_dirs + ('/opt/homebrew/bin', '/usr/local/bin'):
        candidate = Path(d).expanduser() / name
        if candidate.is_file():
            return str(candidate)
    return None

FFMPEG  = _find_bin('ffmpeg') or 'ffmpeg'
FFPROBE = _find_bin('ffprobe') or 'ffprobe'
AUDIBLE = _find_bin('audible', extra_dirs=('~/.local/bin',))  # None if audible-cli isn't installed

CONFIG_PATH = Path.home() / '.aax_convert.json'

# ── Config ────────────────────────────────────────────────────────────────────

def load_config() -> dict:
    if CONFIG_PATH.exists():
        try:
            return json.loads(CONFIG_PATH.read_text())
        except Exception:
            return {}
    return {}


def save_config(data: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(data, indent=2))
    CONFIG_PATH.chmod(0o600)   # owner read/write only — bytes are sensitive


def get_activation_bytes(args_bytes: str | None) -> str | None:
    # Priority: CLI arg → env var → saved config
    if args_bytes:
        return args_bytes.strip().lower()
    env = os.environ.get('AAX_ACTIVATION_BYTES')
    if env:
        return env.strip().lower()
    cfg = load_config()
    return cfg.get('activation_bytes')


# ── ffmpeg helpers ────────────────────────────────────────────────────────────

def check_ffmpeg() -> None:
    try:
        subprocess.run([FFMPEG, '-version'], capture_output=True, check=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        print("ERROR: ffmpeg not found.  Install with:  brew install ffmpeg")
        sys.exit(1)


def probe(aax_path: Path, activation_bytes: str) -> dict:
    """Return parsed ffprobe JSON for the file."""
    cmd = [
        FFPROBE,
        '-activation_bytes', activation_bytes,
        '-v', 'quiet',
        '-print_format', 'json',
        '-show_format',
        '-show_streams',
        '-show_chapters',
        str(aax_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        return {}
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {}


def source_bitrate(probe_data: dict) -> int:
    """Return source audio bitrate in kbps, or 0 if unknown."""
    for stream in probe_data.get('streams', []):
        if stream.get('codec_type') == 'audio':
            br = stream.get('bit_rate') or probe_data.get('format', {}).get('bit_rate', 0)
            try:
                return int(br) // 1000
            except (TypeError, ValueError):
                pass
    return 0


def pretty_duration(seconds: str | float) -> str:
    try:
        total = float(seconds)
    except (TypeError, ValueError):
        return '?'
    h = int(total // 3600)
    m = int((total % 3600) // 60)
    s = int(total % 60)
    return f"{h}h {m:02d}m {s:02d}s" if h else f"{m}m {s:02d}s"


# ── Accurate chapters via Audible's API ─────────────────────────────────────────
#
# The chapter markers embedded in the AAX file itself are a generic fallback
# track (just "Chapter 1", "Chapter 2", ...) that lump front matter (opening
# credits, "Part One", etc.) into the first real chapter — causing every
# chapter number to be off by one versus what the narrator says and what's
# in the print book. The official Audible app never reads that embedded
# track; it fetches the real, curated chapter list from Audible's servers
# by ASIN. We do the same here via audible-cli, falling back to the AAX's
# own (mislabeled) chapters if that isn't possible.

def fetch_library_listing() -> str | None:
    """Return the raw `audible library list` output, or None if unavailable."""
    if not AUDIBLE:
        return None
    try:
        result = subprocess.run(
            [AUDIBLE, 'library', 'list'],
            capture_output=True, text=True, timeout=30,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return result.stdout


def find_asin(library_listing: str, title: str, author: str) -> str | None:
    """Match an AAX file's title/author tags against a library listing to find its ASIN."""
    title_norm = title.strip().lower()
    if not title_norm:
        return None
    author_key = author.strip().lower().split(',')[0].split('&')[0].strip()

    exact, partial = [], []
    for line in library_listing.splitlines():
        parts = line.split(': ', 2)
        if len(parts) != 3:
            continue
        asin, lib_author, lib_title = (p.strip() for p in parts)
        lib_title_norm = lib_title.lower()
        if lib_title_norm == title_norm:
            exact.append((asin, lib_author.lower()))
        elif title_norm in lib_title_norm or lib_title_norm in title_norm:
            partial.append((asin, lib_author.lower()))

    for candidates in (exact, partial):
        if not candidates:
            continue
        if author_key:
            for asin, lib_author in candidates:
                if author_key in lib_author:
                    return asin
        return candidates[0][0]
    return None


def fetch_real_chapters(asin: str) -> dict | None:
    """Fetch the authoritative chapter_info payload for a book from Audible's API."""
    if not AUDIBLE:
        return None
    try:
        result = subprocess.run(
            [AUDIBLE, 'api', f'/1.0/content/{asin}/metadata?response_groups=chapter_info'],
            capture_output=True, text=True, timeout=30,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if result.returncode != 0:
        return None
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None
    return data.get('content_metadata', {}).get('chapter_info')


def flatten_chapters(raw_chapters: list[dict]) -> list[tuple[int, str]]:
    """Flatten Audible's nested Part→Chapter structure into (start_ms, title) pairs, in order."""
    flat: list[tuple[int, str]] = []

    def walk(nodes: list[dict]) -> None:
        for node in nodes:
            flat.append((node['start_offset_ms'], node.get('title', '').strip() or 'Chapter'))
            if node.get('chapters'):
                walk(node['chapters'])

    walk(raw_chapters)
    flat.sort(key=lambda c: c[0])
    return flat


def write_chapters_ffmetadata(chapters: list[tuple[int, str]], total_ms: int, path: Path) -> None:
    """Write an FFMETADATA1 file so ffmpeg can embed a corrected chapter list."""
    def escape(text: str) -> str:
        return (text.replace('\\', '\\\\').replace('=', '\\=')
                    .replace(';', '\\;').replace('#', '\\#').replace('\n', '\\\n'))

    lines = [';FFMETADATA1']
    for i, (start_ms, title) in enumerate(chapters):
        end_ms = chapters[i + 1][0] if i + 1 < len(chapters) else total_ms
        if end_ms <= start_ms:
            continue
        lines += [
            '[CHAPTER]',
            'TIMEBASE=1/1000',
            f'START={start_ms}',
            f'END={end_ms}',
            f'title={escape(title)}',
        ]
    path.write_text('\n'.join(lines) + '\n')


def get_accurate_chapters(
    probe_data: dict, library_listing: str | None,
) -> tuple[list[tuple[int, str]] | None, str]:
    """
    Try to build a corrected chapter list for this book via Audible's API.
    Returns (chapters_or_None, status_message).
    """
    if not AUDIBLE:
        return None, "audible-cli not found — using embedded AAX chapters (may mislabel front matter as Chapter 1)"
    if not library_listing:
        return None, "could not read Audible library — using embedded AAX chapters"

    tags   = probe_data.get('format', {}).get('tags', {})
    title  = tags.get('title', '')
    author = tags.get('artist', tags.get('author', ''))

    asin = find_asin(library_listing, title, author)
    if not asin:
        return None, "book not found in Audible library — using embedded AAX chapters"

    chapter_info = fetch_real_chapters(asin)
    if not chapter_info or not chapter_info.get('chapters'):
        return None, f"Audible API returned no chapter data (ASIN {asin}) — using embedded AAX chapters"

    flat = flatten_chapters(chapter_info['chapters'])
    if not flat:
        return None, f"Audible API returned no chapter data (ASIN {asin}) — using embedded AAX chapters"

    return flat, f"using {len(flat)} accurate chapters from Audible (ASIN {asin})"


# ── Info display ──────────────────────────────────────────────────────────────

def show_info(aax_path: Path, probe_data: dict, chapter_status: str | None = None) -> None:
    tags  = probe_data.get('format', {}).get('tags', {})
    fmt   = probe_data.get('format', {})
    dur   = pretty_duration(fmt.get('duration', '?'))
    br    = source_bitrate(probe_data)
    n_embedded = len(probe_data.get('chapters', []))

    print(f"\n  File     : {aax_path.name}")
    print(f"  Title    : {tags.get('title', '—')}")
    print(f"  Author   : {tags.get('artist', tags.get('author', '—'))}")
    print(f"  Narrator : {tags.get('narrator', tags.get('comment', '—'))}")
    print(f"  Duration : {dur}")
    print(f"  Bitrate  : {br} kbps" if br else "  Bitrate  : unknown")
    print(f"  Year     : {tags.get('date', tags.get('year', '—'))}")
    print(f"  Chapters : {n_embedded} embedded" + (f"  →  {chapter_status}" if chapter_status else ""))


# ── Output filename ───────────────────────────────────────────────────────────

def make_output_path(aax_path: Path, probe_data: dict, output_dir: Path | None) -> Path:
    """
    Derive a clean output filename from metadata title + author.
    Falls back to the input stem if metadata is missing.
    """
    tags   = probe_data.get('format', {}).get('tags', {})
    title  = tags.get('title', '').strip()
    author = tags.get('artist', tags.get('author', '')).strip()

    if title and author:
        # "Author - Title.mp3", sanitised for filesystem
        raw  = f"{author} - {title}"
        stem = ''.join(c if c.isalnum() or c in ' ,-_()' else '_' for c in raw).strip()
    elif title:
        stem = ''.join(c if c.isalnum() or c in ' ,-_()' else '_' for c in title).strip()
    else:
        stem = aax_path.stem

    base = output_dir if output_dir else aax_path.parent
    dest = base / f"{stem}.mp3"

    # Avoid overwriting an existing file
    n = 1
    while dest.exists():
        dest = base / f"{stem} ({n}).mp3"
        n += 1

    return dest


# ── Conversion ────────────────────────────────────────────────────────────────

def convert(
    aax_path: Path,
    output_path: Path,
    activation_bytes: str,
    bitrate: str,
    real_chapters: list[tuple[int, str]] | None = None,
    total_duration_ms: int = 0,
) -> None:
    """Decrypt and convert .aax → .mp3, embedding cover art, metadata, and chapters."""

    # Extract cover art to a temp file so we can embed it cleanly in the MP3
    cover_path: Path | None = None
    with tempfile.NamedTemporaryFile(suffix='.jpg', delete=False) as tmp:
        tmp_cover = Path(tmp.name)

    cover_cmd = [
        FFMPEG, '-y',
        '-activation_bytes', activation_bytes,
        '-i', str(aax_path),
        '-an',                  # audio-only pass skipped — we want the image stream
        '-vcodec', 'copy',
        str(tmp_cover),
    ]
    result = subprocess.run(cover_cmd, capture_output=True)
    if result.returncode == 0 and tmp_cover.stat().st_size > 0:
        cover_path = tmp_cover
    else:
        tmp_cover.unlink(missing_ok=True)

    # If we have an accurate chapter list from Audible, write it as an
    # FFMETADATA file so ffmpeg embeds it instead of the AAX's own
    # (front-matter-mislabeled) chapter track.
    chapters_meta_path: Path | None = None
    if real_chapters:
        with tempfile.NamedTemporaryFile(suffix='.ffmeta', mode='w', delete=False) as tmp:
            chapters_meta_path = Path(tmp.name)
        write_chapters_ffmetadata(real_chapters, total_duration_ms, chapters_meta_path)

    # Main conversion command
    cmd = [
        FFMPEG, '-y',
        '-activation_bytes', activation_bytes,
        '-i', str(aax_path),
    ]
    input_idx = 1

    cover_idx: int | None = None
    if cover_path:
        cmd += ['-i', str(cover_path)]
        cover_idx = input_idx
        input_idx += 1

    chapters_idx: int | None = None
    if chapters_meta_path:
        cmd += ['-f', 'ffmetadata', '-i', str(chapters_meta_path)]
        chapters_idx = input_idx
        input_idx += 1

    cmd += [
        '-map', '0:a',          # audio from .aax
    ]
    if cover_idx is not None:
        cmd += [
            '-map', f'{cover_idx}:v',      # cover image
            '-c:v', 'copy',
            '-metadata:s:v', 'title=Album cover',
            '-metadata:s:v', 'comment=Cover (front)',
        ]

    cmd += [
        '-c:a', 'libmp3lame',
        '-b:a', bitrate,
        '-map_metadata', '0',
    ]
    if chapters_idx is not None:
        cmd += ['-map_chapters', str(chapters_idx)]

    cmd += [
        '-id3v2_version', '3',
        str(output_path),
    ]

    returncode, stderr = progress.run_ffmpeg(cmd, total_duration_ms / 1000, 'Converting')
    if cover_path:
        cover_path.unlink(missing_ok=True)
    if chapters_meta_path:
        chapters_meta_path.unlink(missing_ok=True)

    if returncode != 0:
        print(f"\n  ffmpeg error:\n{stderr[-3000:]}")
        sys.exit(1)


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        prog='aax_convert',
        description='Convert Audible .aax files to high-quality MP3.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Save your activation bytes once:\n"
            "  python3 aax_convert.py --save-bytes 1CEB00DA\n\n"
            "Then just run:\n"
            "  python3 aax_convert.py book.aax\n"
            "  python3 aax_convert.py *.aax --output-dir ~/Audiobooks\n"
        ),
    )

    parser.add_argument('inputs', nargs='*', metavar='FILE_OR_DIR',
                        help='.aax file(s) or a directory containing .aax files')
    parser.add_argument('--bytes', '-b', metavar='HEX',
                        help='Audible activation bytes (8-char hex, e.g. 1CEB00DA)')
    parser.add_argument('--save-bytes', metavar='HEX',
                        help='Save activation bytes to ~/.aax_convert.json and exit')
    parser.add_argument('--output-dir', '-o', metavar='DIR',
                        help='Directory for output MP3s (default: same folder as input)')
    parser.add_argument('--output', metavar='FILE',
                        help='Exact output path — only valid when converting a single file')
    parser.add_argument('--bitrate', default='192k', metavar='RATE',
                        help='MP3 bitrate, e.g. 128k, 192k, 320k (default: 192k)')
    parser.add_argument('--info', action='store_true',
                        help='Show file metadata without converting')
    parser.add_argument('--show-bytes', action='store_true',
                        help='Show the activation bytes currently saved/detected and exit')

    args = parser.parse_args()

    # ── Save bytes and exit ───────────────────────────────────────────────────
    if args.save_bytes:
        b = args.save_bytes.strip().lower()
        cfg = load_config()
        cfg['activation_bytes'] = b
        save_config(cfg)
        print(f"  Saved: {b}  →  {CONFIG_PATH}")
        print(f"  You can now run:  python3 aax_convert.py book.aax")
        sys.exit(0)

    if args.show_bytes:
        found = get_activation_bytes(args.bytes)
        if found:
            print(f"  Activation bytes: {found}")
            print(f"  Source: {'--bytes flag' if args.bytes else ('env var' if os.environ.get('AAX_ACTIVATION_BYTES') else str(CONFIG_PATH))}")
        else:
            print("  No activation bytes found.")
            print(f"  Save them with:  python3 aax_convert.py --save-bytes XXXXXXXX")
        sys.exit(0)

    # ── Resolve inputs ────────────────────────────────────────────────────────
    if not args.inputs:
        print("  Usage:  python3 aax_convert.py book.aax [--bytes XXXXXXXX]")
        print()
        print("  No .aax file specified.")
        activation_bytes = get_activation_bytes(args.bytes)
        if not activation_bytes:
            print("  No activation bytes found either.")
            print("  Save them first:  python3 aax_convert.py --save-bytes XXXXXXXX")
        else:
            print(f"  Activation bytes ready ({activation_bytes}).")
            print("  Just add your .aax file to the command.")
        sys.exit(0)

    aax_files: list[Path] = []
    for raw in args.inputs:
        p = Path(raw).expanduser().resolve()
        if p.is_dir():
            aax_files += sorted(p.glob('*.aax'))
        elif p.suffix.lower() == '.aax':
            if not p.exists():
                print(f"ERROR: File not found: {p}")
                sys.exit(1)
            aax_files.append(p)
        else:
            print(f"ERROR: Not a .aax file or directory: {p}")
            sys.exit(1)

    if not aax_files:
        print("ERROR: No .aax files found.")
        sys.exit(1)

    if args.output and len(aax_files) > 1:
        print("ERROR: --output can only be used with a single input file.")
        sys.exit(1)

    # ── Activation bytes ──────────────────────────────────────────────────────
    activation_bytes = get_activation_bytes(args.bytes)
    if not activation_bytes:
        print("ERROR: Activation bytes not found.")
        print()
        print("  Provide them with:   --bytes 1CEB00DA")
        print("  Or save them once:   python3 aax_convert.py --save-bytes 1CEB00DA")
        print()
        print("  To get your activation bytes:")
        print("    pip3 install audible-cli --break-system-packages")
        print("    audible-cli activation-bytes")
        sys.exit(1)

    output_dir = Path(args.output_dir).expanduser().resolve() if args.output_dir else None
    if output_dir:
        output_dir.mkdir(parents=True, exist_ok=True)

    check_ffmpeg()

    hr = '─' * 60

    # Fetched once and reused for every file in this run, rather than
    # re-querying Audible per book.
    library_listing = fetch_library_listing()

    # ── Process each file ─────────────────────────────────────────────────────
    for i, aax_path in enumerate(aax_files, 1):
        print(f"\n{hr}")
        if len(aax_files) > 1:
            print(f"  [{i}/{len(aax_files)}]  {aax_path.name}")
        else:
            print(f"  AAX-CONVERT")
            print(f"  Input : {aax_path.name}")

        # Probe
        progress.set_item(i, len(aax_files))
        progress.stage('Reading file info')
        print("  Probing file…")
        probe_data = probe(aax_path, activation_bytes)
        if not probe_data:
            print("  ERROR: Could not read file. Check your activation bytes.")
            if len(aax_files) > 1:
                continue
            sys.exit(1)

        real_chapters, chapter_status = get_accurate_chapters(probe_data, library_listing)
        show_info(aax_path, probe_data, chapter_status)

        if args.info:
            continue

        # Output path
        if args.output:
            output_path = Path(args.output).expanduser().resolve()
        else:
            output_path = make_output_path(aax_path, probe_data, output_dir)

        print(f"\n  Output  : {output_path.name}")
        print(f"  Bitrate : {args.bitrate}")
        print(f"  Converting…  (large files take several minutes)")

        total_duration_ms = int(float(probe_data.get('format', {}).get('duration', 0)) * 1000)
        convert(aax_path, output_path, activation_bytes, args.bitrate,
                real_chapters=real_chapters, total_duration_ms=total_duration_ms)

        size_mb = output_path.stat().st_size / (1024 * 1024)
        print(f"  Done  →  {output_path}  ({size_mb:.1f} MB)")
        # Machine-readable marker for the ABCC GUI (hidden from its log view),
        # used to chain converted files into the cleaner.
        if progress.ENABLED:
            print(f"@@OUTPUT\t{output_path}", flush=True)

    print(f"\n{hr}")
    if not args.info:
        print(f"  Finished — {len(aax_files)} file(s) converted.\n")
    else:
        print()


if __name__ == '__main__':
    main()
