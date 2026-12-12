#!/bin/bash
# Finder entry point. Never restart an active controller on a second double-click.
set -e
cd "$(dirname "$0")"
if [[ -x dist/MAAStory.app/Contents/MacOS/MAAStory ]]; then
    exec /usr/bin/open dist/MAAStory.app
fi
exec ./script/build_and_run.sh
