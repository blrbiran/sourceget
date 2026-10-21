#!/usr/bin/env bash
#
# Install sourceget: two symlinks on PATH, and a Registry for it to answer from.
#
#   ./install.sh [BASE_DIR]
#
# BASE_DIR is the directory your checkouts live under. It is only used when
# there is no Registry yet; an existing one is never touched.
#
# Honours $SOURCEGET_CONFIG for the Registry path and $SOURCEGET_BIN_DIR for
# where the symlink goes. Safe to run again: it changes nothing that is
# already in place, and refuses rather than overwrite anything it did not put
# there itself.

set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
script="$repo/sourceget.py"
bin_dir="${SOURCEGET_BIN_DIR:-$HOME/.local/bin}"
link="$bin_dir/sourceget"
short_link="$bin_dir/srcget"
registry="${SOURCEGET_CONFIG:-$HOME/.sourceget/repos.json}"
base_dir="${1:-$HOME/code}"

die() { echo "error: $*" >&2; exit 1; }

[ -f "$script" ] || die "$script is missing"

# 3.9 is the floor: sourceget uses Path.is_relative_to.
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' \
    || die "python3 is $(python3 -V 2>&1), and sourceget needs 3.9 or newer"

chmod +x "$script"

# --- the symlinks ---------------------------------------------------------

# Link one name, and say what stands in the way when something else holds it.
# The second argument decides whether a collision is fatal: only the canonical
# name is. srcget is a shortcut, not a second product, so letting it fail an
# otherwise complete install would leave an idempotent script exiting 1 for
# good - the main link is already in place and re-running would never fix it.
link_name() {
    local link="$1" fatal="$2" current conflict
    if [ -L "$link" ]; then
        current="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$link")"
        if [ "$current" = "$script" ]; then
            echo "  already linked  $link"
            return 0
        fi
        conflict="$link already points at $current"
    elif [ -e "$link" ]; then
        conflict="$link exists and is not a symlink"
    else
        ln -s "$script" "$link"
        echo "  linked          $link -> $script"
        return 0
    fi
    conflict="$conflict; remove it first if you meant to replace it"
    if [ "$fatal" = fatal ]; then
        die "$conflict"
    fi
    echo "  note            $conflict"
}

mkdir -p "$bin_dir"
link_name "$link" fatal
link_name "$short_link" optional

case ":$PATH:" in
    *":$bin_dir:"*) ;;
    *) echo "  note            $bin_dir is not on your PATH" ;;
esac

# --- the registry ---------------------------------------------------------

# Never overwritten. It is the only copy: it lives outside version control on
# purpose (docs/adr/0002), so there is no history to recover it from.
if [ -e "$registry" ]; then
    echo "  registry kept   $registry"
else
    mkdir -p "$(dirname "$registry")"
    cat > "$registry" <<JSON
{
  "collections": {
    "$base_dir": {
      "tracked_repos": {},

      "untracked_repos": {},

      "ignored_repos": [],

      "ignored_dirs": []
    }
  }
}
JSON
    echo "  registry written $registry  (base_dir: $base_dir)"
    echo
    echo "Next: run 'sourceget scan' to classify the repositories under $base_dir."
fi
