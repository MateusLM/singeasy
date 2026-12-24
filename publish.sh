#!/usr/bin/env bash
# Builds the website and puts it on the gh-pages branch, from where GitHub Pages shows it.
# The reader isn't part of it: GitHub can't run it.
set -euo pipefail
cd "$(dirname "$0")"
npm --prefix web run check && npm --prefix web test && npm --prefix web run build
remote="$(git remote get-url origin)"
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
cp -r web/dist/. "$out"
touch "$out/.nojekyll"
git -C "$out" init -q -b gh-pages
git -C "$out" add -A
git -C "$out" -c user.name="$(git config user.name)" -c user.email="$(git config user.email)" commit -qm "Website from $(git rev-parse --short HEAD)"
git -C "$out" push -q --force "$remote" gh-pages
echo "Published."
