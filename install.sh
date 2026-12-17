#!/bin/sh
# Idempotent install (macOS): venv (uv + Python 3.15), CLI wrapper, skill.
# The long-running web service is managed by svc-panel, not installed here.
set -e
# wrapper cds into the repo so `-m filedex.cli` resolves
cd "$(dirname "$0")"
REPO="$(pwd)"
UV="$(command -v uv || true)"
[ -n "$UV" ] || { echo "uv not found (brew install uv)" >&2; exit 1; }
[ -x .venv/bin/python ] || "$UV" venv --python 3.15 .venv
"$UV" pip install -q --link-mode=clone -p .venv/bin/python -r requirements.txt
# frontend: Preact + Vite, built into web/dist (served by the web server)
(cd web && { [ -d node_modules/vite ] || npm install --no-audit --no-fund; } && npm run build >/dev/null)
mkdir -p ~/.local/bin
sed "s|@REPO@|$REPO|g" deploy/filedex > ~/.local/bin/filedex
chmod 755 ~/.local/bin/filedex
mkdir -p ~/.agents/skills/filedex ~/.claude/skills/filedex
cp SKILL.md ~/.agents/skills/filedex/SKILL.md
cp SKILL.md ~/.claude/skills/filedex/SKILL.md
.venv/bin/python -W ignore -m unittest discover -s tests -q 2>&1 | tail -1
echo "installed. The web service is run by svc-panel (register: cwd=$REPO, command=$REPO/.venv/bin/python -m filedex.cli serve)"
