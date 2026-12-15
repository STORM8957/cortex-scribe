#!/bin/sh
# Builds inkling.html from the modules, in the order listed in src/ORDER.txt.
# It runs scripts/build.mjs (Node), which also puts the Blender add-on inside (Blender tab → Get the add-on).
# Without Node, the modules are only joined, and the app's add-on download stays empty: install Node.
cd "$(dirname "$0")" || exit 1
if command -v node >/dev/null 2>&1; then
  node scripts/build.mjs "$@"
else
  (cd src && cat $(cat ORDER.txt)) > inkling.html && echo "built inkling.html (WITHOUT the Blender add-on: Node is missing)"
fi
