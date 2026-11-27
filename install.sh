#!/bin/sh
# Idempotent install: venv, CLI wrapper, skill, user systemd service.
set -e
# wrapper cds into the repo so `-m filedex.cli` resolves
cd "$(dirname "$0")"
[ -x .venv/bin/python ] || ~/.local/bin/uv venv .venv
~/.local/bin/uv pip install -q -p .venv/bin/python -r requirements.txt
# frontend: Preact + Vite, built into web/dist (served by the web server)
(cd web && { [ -d node_modules ] || npm install --no-audit --no-fund; } && npm run build >/dev/null)
install -m 755 deploy/filedex ~/.local/bin/filedex
mkdir -p ~/.agents/skills/filedex ~/.claude/skills
cp SKILL.md ~/.agents/skills/filedex/SKILL.md
ln -sfn ~/.agents/skills/filedex ~/.claude/skills/filedex
mkdir -p ~/.config/systemd/user
cp deploy/filedex.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now filedex
.venv/bin/python -W ignore -m unittest discover -s tests -q 2>&1 | tail -1
systemctl --user restart filedex
echo "installed; nginx block is in deploy/nginx.conf (appended to ~/nginx/sites.conf)"
