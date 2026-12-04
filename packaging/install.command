#!/bin/bash
# SocialOps local installer. Double-click after opening the .dmg (see README-INSTALL.txt).
# Creates an isolated Python environment under ~/Library/Application Support/SocialOps.
# Never overwrites an existing config or database.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/source"
APP="$HOME/Library/Application Support/SocialOps"
BIN="$HOME/.local/bin"

say() { printf '\n== %s\n' "$1"; }

say "Looking for Python 3.12 or newer"
PY=""
for candidate in python3.13 python3.12 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then
    if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
      PY="$(command -v "$candidate")"
      break
    fi
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.12+ not found."
  echo "Install it with Homebrew:  brew install python@3.12"
  echo "or from https://www.python.org/downloads/ then run this installer again."
  read -n 1 -s -r -p "Press any key to close."; exit 1
fi
echo "Using $PY"

say "Creating the app environment"
mkdir -p "$APP"
if [ ! -x "$APP/venv/bin/python" ]; then
  "$PY" -m venv "$APP/venv"
fi
"$APP/venv/bin/python" -m pip install --quiet --upgrade pip

say "Installing SocialOps (with optional lead tools)"
"$APP/venv/bin/python" -m pip install --quiet "$SRC[leads]"

say "First-run setup (folders, config, database; existing files are kept)"
"$APP/venv/bin/socialops" setup

say "Health check"
"$APP/venv/bin/socialops" doctor || true

say "Command line access"
mkdir -p "$BIN"
ln -sf "$APP/venv/bin/socialops" "$BIN/socialops"
echo "Linked $BIN/socialops"
case ":$PATH:" in
  *":$BIN:"*) ;;
  *) echo "Add this to ~/.zshrc so 'socialops' works in new Terminal windows:"
     echo '  export PATH="$HOME/.local/bin:$PATH"' ;;
esac

say "Done"
echo "Next: edit your config:  open \"$APP/brands.toml\""
echo "Then run:                socialops doctor"
read -n 1 -s -r -p "Press any key to close."
echo
