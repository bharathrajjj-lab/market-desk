#!/usr/bin/env bash
# Copies the page itself (index.html + chart library) from the main branch into ./_site,
# so a passcode change in index.html goes live on the next run of either robot.
set -euo pipefail
mkdir -p _site/data
cp index.html _site/
rm -rf _site/vendor && cp -r vendor _site/
