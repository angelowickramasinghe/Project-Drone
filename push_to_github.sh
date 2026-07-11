#!/bin/zsh
export PATH="$HOME/.local/bin:$PATH"
set -e
cd "/Users/angelowickramasinghe/Documents/Grok/Project Drone"

if ! gh auth status 2>&1 | grep -q "Logged in"; then
  echo "Not logged in. Run: gh auth login --web"
  exit 1
fi

# Create repo if missing, then push
if ! gh repo view angelowickramasinghe/Project-Drone >/dev/null 2>&1; then
  gh repo create Project-Drone --public --source=. --remote=origin --description "AeroFC-1S 1S brushed micro-quad flight controller (KiCad) — schematic, PCB, Gerbers, LCSC BOM" --push
else
  git remote remove origin 2>/dev/null || true
  git remote add origin "https://github.com/angelowickramasinghe/Project-Drone.git"
  git push -u origin main
fi

echo "Done: https://github.com/angelowickramasinghe/Project-Drone"
gh repo view --web
