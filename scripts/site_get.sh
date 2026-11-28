#!/usr/bin/env bash
# Fetches the published site (kept on the "site-data" branch) into ./_site
# so the robots can update it. Creates an empty one on the very first run.
set -euo pipefail
URL="${SITE_REMOTE:-https://x-access-token:${GITHUB_TOKEN}@github.com/${GITHUB_REPOSITORY}.git}"
rm -rf _site
if git clone -q --depth 1 --branch site-data "$URL" _site 2>/dev/null; then
  echo "Loaded the existing site."
else
  mkdir -p _site && cd _site && git init -q && git checkout -q --orphan site-data && git remote add origin "$URL"
  echo "No site yet - starting a new one."
fi
