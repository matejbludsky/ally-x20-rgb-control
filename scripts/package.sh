#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
package_dir="$root/package/ally-x20-rgb-control"
archive="$root/ally-x20-rgb-control.zip"

cd "$root"
test -f dist/index.js

rm -rf "$root/package"
rm -f "$archive"
mkdir -p "$package_dir"
cp plugin.json package.json main.py hidraw_backend.py README.md LICENSE "$package_dir/"
cp -R dist "$package_dir/"

(
  cd "$root/package"
  zip -qr "$archive" ally-x20-rgb-control
)

printf 'Created %s\n' "$archive"
