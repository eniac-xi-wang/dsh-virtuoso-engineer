#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
destination="$root/dsh-plugin/skills/virtuoso-harness"
runtime_dst="$root/dsh-plugin/runtime/virtuoso_harness"

case "$destination" in
  "$root/dsh-plugin/skills/virtuoso-harness") ;;
  *) exit 1 ;;
esac

rm -rf -- "$destination"
mkdir -p -- "$destination"
cp -- "$root/SKILL.md" "$destination/SKILL.md"
cp -R -- "$root/references" "$destination/references"

rm -rf -- "$runtime_dst"
mkdir -p -- "$root/dsh-plugin/runtime"
cp -R -- "$root/src/virtuoso_harness" "$runtime_dst"
find "$runtime_dst" -name '__pycache__' -type d -exec rm -rf {} +
find "$runtime_dst" -name '*.pyc' -delete
chmod +x "$root/dsh-plugin/bin/vh"
