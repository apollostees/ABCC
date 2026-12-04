#!/bin/bash
# Builds ABCC.app in the project directory.
# Run once after cloning, and again after any code change (the .app is a
# frozen snapshot — it does not read the .py files in this folder).
#
#   bash build_app.sh            # build ./ABCC.app
#   bash build_app.sh --install  # build, then copy to /Applications
set -e

cd "$(dirname "$0")"
PROJECT_DIR="$(pwd)"

# ── 1. venv + dependencies ────────────────────────────────────────────────────
if [ ! -f .venv/bin/python ]; then
    echo "Creating venv …"
    python3 -m venv .venv
fi
echo "Installing dependencies …"
.venv/bin/pip install -q -r requirements.txt

# ── 2. Icon (.icns) from assets/icon.png ──────────────────────────────────────
mkdir -p build
ICONSET="build/ABCC.iconset"
rm -rf "$ICONSET" && mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
    sips -z $s $s           assets/icon.png --out "$ICONSET/icon_${s}x${s}.png"    > /dev/null
    sips -z $((s*2)) $((s*2)) assets/icon.png --out "$ICONSET/icon_${s}x${s}@2x.png" > /dev/null
done
iconutil -c icns "$ICONSET" -o build/ABCC.icns
echo "  Icon built."

# ── 3. Freeze with PyInstaller ────────────────────────────────────────────────
echo "Building app (takes a few minutes — torch/whisper are large) …"
.venv/bin/pyinstaller --noconfirm --log-level WARN abcc.spec

# ── 4. Place the bundle ───────────────────────────────────────────────────────
rm -rf "$PROJECT_DIR/ABCC.app"
ditto dist/ABCC.app "$PROJECT_DIR/ABCC.app"
echo ""
echo "Done!  $PROJECT_DIR/ABCC.app"

if [ "$1" == "--install" ]; then
    rm -rf /Applications/ABCC.app
    ditto dist/ABCC.app /Applications/ABCC.app
    echo "Installed to /Applications/ABCC.app"
fi
