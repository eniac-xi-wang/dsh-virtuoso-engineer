#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
destination="$root/dsh-plugin/skills/virtuoso-harness"

case "$destination" in
  "$root/dsh-plugin/skills/virtuoso-harness") ;;
  *) exit 1 ;;
esac

rm -rf -- "$destination"
mkdir -p -- "$destination"
cp -- "$root/SKILL.md" "$destination/SKILL.md"
cp -R -- "$root/references" "$destination/references"
