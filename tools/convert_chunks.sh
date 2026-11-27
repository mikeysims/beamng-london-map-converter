#!/bin/sh
# Convert GLB chunks to BeamNG DAE shapes.  Usage: sh tools/convert_chunks.sh 21 22 63 ...   (or: all)
cd "$(dirname "$0")/.." || exit 1
BLENDER="${GW_BLENDER:-$(command -v blender || echo "/c/Program Files/Blender Foundation/Blender 5.2/blender.exe")}"
OUT=build/getaway_london/levels/getaway_london/art/shapes/chunks
if [ "$1" = "all" ]; then
  set -- $(ls source | sed -n 's/^big\([0-9]*\)\.glb$/\1/p' | sort -n)
fi
mkdir -p "$OUT/textures" logs
for n in "$@"; do
  if [ -f "$OUT/big$n.meta.json" ] && [ "$OUT/big$n.meta.json" -nt "source/big$n.glb" ] && [ -z "$FORCE" ]; then
    echo "skip big$n"; continue
  fi
  "$BLENDER" -b --factory-startup -P tools/convert_chunk.py -- "source/big$n.glb" "$OUT" build/texcache "big$n" > "logs/big$n.log" 2>&1
  grep -h "CHUNK_OK" "logs/big$n.log" || { echo "FAILED big$n (see logs/big$n.log)"; tail -5 "logs/big$n.log"; }
done
