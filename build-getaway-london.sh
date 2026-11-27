#!/bin/sh
# Getaway London map builder for Linux (and macOS from a terminal).
# Needs Python 3.9+ with tkinter, and Blender 4.2+.
cd "$(dirname "$0")" || exit 1
PY=""
for c in python3 python; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then
        PY="$c"; break
    fi
done
if [ -z "$PY" ]; then
    echo "Python 3.9 or newer not found. Install it with your package manager (or from https://www.python.org/downloads/)."
    exit 1
fi
if ! "$PY" -c 'import tkinter' 2>/dev/null; then
    echo "Python's tkinter module is missing, so the builder window can't open."
    echo "  Debian/Ubuntu: sudo apt install python3-tk"
    echo "  Fedora:        sudo dnf install python3-tkinter"
    echo "  Arch:          sudo pacman -S tk"
    echo "  macOS (Homebrew): brew install python-tk"
    echo "Or build without the window:  $PY tools/pipeline.py --help"
    exit 1
fi
exec "$PY" tools/gw_builder.py "$@"
