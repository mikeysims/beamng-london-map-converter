#!/bin/sh
# Getaway London map builder for macOS: double-click in Finder.
# Needs Python 3.9+ (python.org installer includes tkinter) and Blender 4.2+.
cd "$(dirname "$0")" || exit 1
exec sh ./build-getaway-london.sh "$@"
