"""From a count A record: which sets of refusal reasons, once a rule read them, would leave how many functions with no
refusal. An upper bound each time: a refused piece is not walked further, so more refusals may sit inside it.

    python combos.py RECORD.json [--never REASON,REASON,...] [--k 3] [--top 25]

`--never` names reasons no rule will read soon (they are left out of every set). The greedy order adds, at each step,
the reason that frees the most functions together with the ones already chosen; a tie is broken by the count of
functions the reason appears in.
"""
import itertools
import json
import sys
from collections import Counter


def main(argv):
    with open(argv[0], encoding="utf-8") as f:
        rec = json.load(f)
    never, k, top = set(), 3, 25
    rest = argv[1:]
    while rest:
        a = rest.pop(0)
        if a == "--never":
            never = set(rest.pop(0).split(","))
        elif a == "--k":
            k = int(rest.pop(0))
        elif a == "--top":
            top = int(rest.pop(0))
    sets = Counter()
    for r in rec["rows"]:
        reasons = frozenset(x[0] for x in r["refusals"])
        if reasons:
            sets[reasons] += 1
    print("functions refused:", sum(sets.values()), " distinct sets of reasons:", len(sets))
    print()
    print("the most common whole sets of reasons")
    for s, n in sets.most_common(top):
        print(f"  {n:4}  {', '.join(sorted(s))}")
    reasons = sorted({x for s in sets for x in s} - never)
    usable = {s: n for s, n in sets.items() if not (s & never)}
    print()
    print("functions with none of the reasons named by --never:", sum(usable.values()))

    def freed(chosen):
        return sum(n for s, n in usable.items() if s <= chosen)

    for size in range(1, k + 1):
        best = []
        for combo in itertools.combinations(reasons, size):
            n = freed(frozenset(combo))
            if n:
                best.append((n, combo))
        best.sort(key=lambda t: (-t[0], t[1]))
        print()
        print(f"the best sets of {size}")
        for n, combo in best[:top if size > 1 else 40]:
            print(f"  {n:4}  {', '.join(combo)}")
    print()
    print("greedy order (each line: the reason added, functions freed so far)")
    chosen, anywhere = set(), Counter()
    for s, n in usable.items():
        for x in s:
            anywhere[x] += n
    for _ in range(min(len(reasons), 30)):
        pick = max((x for x in reasons if x not in chosen), key=lambda x: (freed(frozenset(chosen | {x})), anywhere[x]),
                   default=None)
        if pick is None:
            break
        chosen.add(pick)
        print(f"  {freed(frozenset(chosen)):4}  + {pick}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
