#!/bin/bash
# Every proof, then every planted bug in bugs.txt:   JOBS=6 bash formal/all.sh     (JOBS = how many run at once, default 4)
# Results in formal/work/all.txt, compared with expected.txt by check.py. The exit code is 0 only if every line agrees.
# The long tasks are started first; each has a limit of LIMIT seconds (default 6000).
HERE="$(cd "$(dirname "$0")" && pwd)"; export HERE LIMIT="${LIMIT:-6000}"
PY=python3; [ -n "${MSYSTEM:-}" ] && PY=python
rm -rf "$HERE/work/results"; mkdir -p "$HERE/work/results"
L="$HERE/work/jobs.txt"; : > "$L"; N=100
add() { N=$((N + 1)); echo "$N $1 $2 $3 $4" >> "$L"; }          # number, block, task, bug or -, noinv or -
for B in engine cluster clear iso rdfree chip glitch_filter fifo host_spi host_spi_limit pinbank pinbank_nc serialiser receiver loop; do
    for T in $(sed -n '/^\[tasks\]/,/^\[/p' "$HERE/$B.sby" | grep -vE '^\[|^$|^#' | awk '{print $1}'); do add "$B" "$T" - -; done
done
while read -r BUGNAME B T OPT; do add "$B" "$T" "$BUGNAME" "${OPT:--}"; done < <(grep -vE '^#|^$' "$HERE/bugs.txt")
one() {
    NI=""; [ "$5" = noinv ] && NI=1; BG="$4"; [ "$BG" = - ] && BG=""
    BUG="$BG" NOINV="$NI" timeout "$LIMIT" bash "$HERE/run.sh" "$2" "$3" > "$HERE/work/results/$1.txt" 2>&1
    [ -s "$HERE/work/results/$1.txt" ] || echo "$2${BG:+_$BG} $3: ERROR (time limit or no result)" > "$HERE/work/results/$1.txt"
    cat "$HERE/work/results/$1.txt"
}
export -f one
{ grep -E ' (chip|rdfree|loop|clear|host_spi) ' "$L"; grep -vE ' (chip|rdfree|loop|clear|host_spi) ' "$L"; } \
    | xargs -P "${JOBS:-4}" -L 1 bash -c 'one "$@"' _
cat "$HERE"/work/results/*.txt > "$HERE/work/all.txt"
"$PY" "$HERE/check.py" "$HERE/work/all.txt" "$HERE/expected.txt"
