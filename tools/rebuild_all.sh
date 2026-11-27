#!/bin/sh
# Full rebuild: shared atlas plan -> paint atlas pages -> convert all chunks -> textures + level files.
# Usage: sh tools/rebuild_all.sh
cd "$(dirname "$0")/.." || exit 1
BLENDER="${GW_BLENDER:-$(command -v blender || echo "/c/Program Files/Blender Foundation/Blender 5.2/blender.exe")}"
W=$(pwd -W)
set -e
echo "== layout";  python -I tools/global_layout.py
echo "== compose"; "$BLENDER" -b --factory-startup -P tools/compose_atlases.py -- "$W/build/global_atlas.json" "$W/build/atlases" 2>&1 | grep -E "COMPOSE_OK|Error|Traceback"
echo "== convert"
ls source | sed -n 's/^big\([0-9]*\)\.glb$/\1/p' | sort -n | FORCE=1 xargs -P 6 -n 1 sh tools/convert_chunks.sh > logs/full_run.txt 2>&1 || true
echo "OK: $(grep -c CHUNK_OK logs/full_run.txt)  FAILED: $(grep -c FAILED logs/full_run.txt)"
grep -A5 FAILED logs/full_run.txt | head -20 || true
echo "== level";   python -I tools/build_level.py
