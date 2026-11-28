#!/usr/bin/env bash
# Saves ./_site back to the "site-data" branch (always a single commit, so the
# repository never grows) and tells the workflow whether anything changed.
set -euo pipefail
cd _site
touch .nojekyll
git config user.name "market-desk-robot"
git config user.email "actions@users.noreply.github.com"
git add -A
if git rev-parse -q --verify HEAD >/dev/null && git diff --cached --quiet; then
  echo "Nothing changed."
  echo "changed=false" >> "${GITHUB_OUTPUT:-/dev/null}"
  exit 0
fi
MSG="Site update $(TZ=Asia/Kolkata date '+%d %b %Y %H:%M IST')"
if git rev-parse -q --verify HEAD >/dev/null; then git commit -q --amend -m "$MSG"; else git commit -q -m "$MSG"; fi
git push -q -f origin site-data
echo "changed=true" >> "${GITHUB_OUTPUT:-/dev/null}"
echo "Saved: $MSG"
