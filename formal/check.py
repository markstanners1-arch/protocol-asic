"""python check.py <all.txt> <expected.txt>: every expected line must be there with the expected PASS or FAIL, and no others."""
import re, sys

def load(path):
    out = {}
    for line in open(path, encoding="utf-8", errors="replace"):
        m = re.match(r"(\S+ \S+): (PASS|FAIL|ERROR|TIMEOUT|UNKNOWN)\b", line)
        if m:
            if m[1] in out:
                sys.exit("listed twice: " + m[1])
            out[m[1]] = m[2]
    return out

got, want = load(sys.argv[1]), load(sys.argv[2])
bad = ["%s: expected %s, got %s" % (k, want.get(k, "no such line"), got.get(k, "no result"))
       for k in sorted(set(got) | set(want)) if got.get(k) != want.get(k)]
print("\n".join(bad))
print("%d results, %d as expected: %s" % (len(got), sum(got.get(k) == v for k, v in want.items()), "FAIL" if bad or not want else "PASS"))
sys.exit(1 if bad or not want else 0)
