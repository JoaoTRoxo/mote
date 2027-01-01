#!/usr/bin/env bash
# Keep Mote's Rust files at about 1,000 lines (see AGENTS.md): over that, a
# file gets a warning, and over the hard limit the check fails.

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

target=1000
limit=1100

status=0
checked=0
warnings=0

while IFS= read -r -d '' path; do
    ((checked += 1))
    lines=$(awk 'END { print NR }' "$path")

    if ((lines > limit)); then
        echo "error: $path has $lines lines; the hard limit is $limit: split it by what it does" >&2
        status=1
    elif ((lines > target)); then
        echo "warning: $path has $lines lines; files should stay under about $target" >&2
        ((warnings += 1))
    fi
done < <(find build.rs src -name '*.rs' -print0 | sort -z)

if ((checked == 0)); then
    echo "error: no Rust files found in $PWD" >&2
    exit 1
fi

echo "source-size check: $checked files checked, $warnings warning(s)"
exit "$status"
