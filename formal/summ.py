"""One summary line for a SymbiYosys task log: python summ.py <tag> <task> <log>. Exit code 0 only for PASS."""
import re, sys

tag, task, path = sys.argv[1:4]
log = open(path, errors="replace").read()
m = re.findall(r"DONE \(([A-Z]+)", log)
status = m[-1] if m else "ERROR"
extra = []
steps = [int(x) for x in re.findall(r"Trying induction in step (\d+)", log)]
if "Temporal induction successful" in log and steps:
    extra.append("induction closed at k=%d" % (steps[0] - steps[-1]))
else:
    d = re.findall(r"Checking assertions in steps? (\d+)(?: to (\d+))?", log)
    if d:
        extra.append("bounded, to step %s" % (d[-1][1] or d[-1][0]))
nc = len(set(re.findall(r"Reached cover statement in step \d+ at [^\n]*", log)))
if nc:
    extra.append("%d cover points reached" % nc)
unreached = re.findall(r"Unreached cover statement at [^\n]*", log)
if unreached:
    extra.append("%d cover points NOT reached" % len(set(unreached)))
# real counterexamples only (from reset): what the induction step reports is not a reachable state
fails = {}
step = None
for line in log.splitlines():
    if ".induction:" in line:
        continue
    s = re.search(r"Checking assertions in step (\d+)", line)
    if s:
        step = int(s.group(1))
    a = re.search(r"Assert failed in [^:]*: (\S+)", line)
    if a:
        name = a.group(1).split(".")[-1]
        fails.setdefault(name, step)
if fails:
    extra.append("failing: " + ", ".join("%s (step %s)" % (n, s) for n, s in sorted(fails.items(), key=lambda x: (x[1] or 0, x[0]))))
print("%s %s: %s%s" % (tag, task, status, (" (" + "; ".join(extra) + ")") if extra else ""))
if status == "ERROR":
    for line in log.splitlines():
        if re.search(r"ERROR|error:", line):
            print("   ", line)
sys.exit(0 if status == "PASS" else 1)
