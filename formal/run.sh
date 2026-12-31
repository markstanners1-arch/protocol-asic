#!/bin/bash
# Formal proofs with SymbiYosys:
#   bash formal/run.sh <block> [task ...]             block = the name of a .sby file here; tasks as in it
#   BUG=<name> bash formal/run.sh <block> [task ...]  on a copy of src/ with one planted bug (plant.py)
# Needs the OSS CAD Suite and Python 3 on PATH. src/ is copied to formal/work/ for every task and never changed.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
[ -d /d/Tools/oss-cad-suite ] && export PATH="/d/Tools/oss-cad-suite/bin:/d/Tools/oss-cad-suite/lib:$PATH"
PY=python3; [ -n "${MSYSTEM:-}" ] && PY=python
BLOCK="${1:?block name}"; shift
BUG="${BUG:-}"
TAG="$BLOCK${BUG:+_$BUG}"
TASKS="$*"
[ -z "$TASKS" ] && TASKS="$(sed -n '/^\[tasks\]/,/^\[/p' "$HERE/$BLOCK.sby" | grep -vE '^\[|^$|^#' | awk '{print $1}')"
RC=0
for T in $TASKS; do
    W="$HERE/work/${TAG}__$T"
    rm -rf "$W" 2>/dev/null
    [ -e "$W" ] && { echo "$TAG $T: ERROR, work folder in use"; exit 3; }
    mkdir -p "$W/src"
    cp "$HERE"/../src/*.v "$W/src/"
    cp -r "$HERE/$BLOCK.sby" "$HERE"/*_props.sv "$HERE/defs" "$W/"
    if [ -n "$BUG" ]; then "$PY" "$HERE/plant.py" "$BUG" "$W" "$BLOCK" || exit 2; fi
    if [ "$BLOCK" = cluster ] || [ "$BLOCK" = pinbank_nc ]; then   # the power-on clear taken as done; proved in clear.sby
        "$PY" - "$W/src/cluster.v" <<'PYEOF' || exit 2
import sys
p = sys.argv[1]; s = open(p, newline="").read()
a = "wire       clearing = !clr_cnt[6];"
assert s.count(a) == 1, "cluster.v: the clearing line not found once"
open(p, "w", newline="").write(s.replace(a, "wire       clearing = 1'b0;   // formal harness: the power-on clear taken as done"))
PYEOF
    fi
    (cd "$W" && sby -f "$BLOCK.sby" "$T" > "$T.log" 2>&1; "$PY" "$HERE/summ.py" "$TAG" "$T" "$T.log") || RC=1
done
exit $RC
