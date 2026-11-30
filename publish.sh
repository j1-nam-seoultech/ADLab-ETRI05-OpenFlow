#!/usr/bin/env bash
# Publish ADLab ETRI05 OpenFlow to the PUBLIC repository j1-nam-seoultech/ADLab-ETRI05-OpenFlow.
# Needs the GitHub CLI (gh) logged in as j1-nam-seoultech:  gh auth login
set -euo pipefail
cd "$(dirname "$0")"
if command -v gh >/dev/null 2>&1; then GH=gh; else GH=$(ls -d "$HOME"/tools/gh_*_linux_amd64/bin/gh 2>/dev/null | tail -1); fi
if [ -z "${GH:-}" ]; then echo "gh not found" >&2; exit 1; fi
gh() { "$GH" "$@"; }
OWNER=j1-nam-seoultech
REPO=ADLab-ETRI05-OpenFlow
ME=$(gh api user --jq .login)
if [ "$ME" != "$OWNER" ]; then echo "gh is logged in as '$ME', not '$OWNER'" >&2; exit 1; fi
if ! gh repo view "$OWNER/$REPO" >/dev/null 2>&1; then
  gh repo create "$OWNER/$REPO" --public \
    --description "Open-source flow package builder for the ETRI 0.5 um 12T standard cells (AD Lab, SeoulTech). No ETRI data included."
fi
git remote remove origin 2>/dev/null || true
git remote add origin "https://github.com/$OWNER/$REPO.git"
git -c "credential.helper=!$GH auth git-credential" push -u origin main
echo "done: https://github.com/$OWNER/$REPO"
