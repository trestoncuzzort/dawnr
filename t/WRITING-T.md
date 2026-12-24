# Writing t that more provers accept

Rules for writing a t task so that more of its seven provers (Dafny, Verus, F*,
Lean, SPARK, Frama-C, Rocq) accept it. Each rule changes how a specification is
said, never what it promises. The examples are fragments. Each good one
completes to a whole task that `surface.py` parses and `check_wf.py` accepts
on the present code.

## How it was measured

The rules come from 18 tasks that few provers accepted, rewritten until more
did. Most rules were seen on one to three of those tasks, so read each gain as
one observation.

The page was then tried on 24 other tasks by two writers, one run each and
without any prover's answer. With the page 8 tasks were proved by five or more
provers, without it 3; by at least one prover 18 against 15; single proofs came
to 68 against 44. One task was proved by all seven either way.

A range such as 0 to 6 in a rule heading gives the number of provers that
proved one task before and after the rule. The rules are ordered by gain.

## Rules

### 1. A spec function must be defined for every argument (gained 4 to 6)

The provers check its body for all inputs, not only the ones you call it
with. Guard every index, slice and recursion.

Bad:

```
spec fun total(a: seq, n: int): int decreases n = if n <= 0 then 0 else total(a, n - 1) + a[n - 1]
```

Good:

```
spec fun total(a: seq, n: int): int decreases n = if n <= 0 or n > len(a) then 0 else total(a, n - 1) + a[n - 1]
```

Two indexes need both guarded (`i < 0 or i >= len(a)`), and `s[0]` needs
`len(s) == 0` handled first. A recursion on `a / 2` needs `a < 0` in the
guard, not only `a == 0`.

Bad:

```
= if i <= 0 then s[0] else max(pmax(s, i - 1), s[i])
```

Good:

```
= if len(s) == 0 then 0 else if i <= 0 or i >= len(s) then s[0] else max(pmax(s, i - 1), s[i])
```

### 2. Sorted, and any other order fact: say it over all pairs (0 to 6)

Bad:

```
requires forall i in [0, len(a) - 1) . a[i] <= a[i + 1]
```

Good:

```
requires forall i in [0, len(a)) . forall j in [i, len(a)) . a[i] <= a[j]
```

Keeping neighbours and proving two lemmas reached only 4.

### 3. When the spec says f(x), the body can call f(x) (2 to 6, 1 to 5; Frama-C refuses it)

Computing the same value with your own inner loop proved on far fewer.

Bad:

```
var c: int := 0; var j: int := 0; while j < len(s) invariant c == occn(s, s[i], j) ... { ... }
```

Good:

```
var c: int := occn(s, s[i], len(s));
```

### 4. Count, sum, filter: a recursive spec function over a prefix length (1 to 6; 3 to 5)

Do not use `sum(..)`, `sum(s[0..i])` or `len([c for c in s if p(c)])` in
contracts and invariants.

Bad:

```
invariant sm == sum(s[0..i])
```

Good:

```
spec fun suml(s: seq, n: int): int decreases n = if n <= 0 or n > len(s) then 0 else suml(s, n - 1) + s[n - 1]
invariant sm == suml(s, i)
```

Recurse the way the loop counts: `f(s, n)` is about the first `n` elements,
and the invariant says `r == f(s, i)`.

### 5. A recursive definition wants a recursive body, not a table (1 to 5)

Bad:

```
var f: seq := [0]; while i <= n invariant forall k in [0, i) . f[k] == g(k) ...
```

Good, in a task that carries `decreases n`:

```
if n <= 1 { r := n; } else { var p: int := halve_sum(n / 2); r := p + n; }
```

A call to a `method` must be the whole right side of a `var` or an assignment;
a task may call itself inside a larger expression.

### 6. Bound every loop index on both sides, and the guard of rule 1 still applies (0 to 4; needed both)

Bad:

```
while i + len(sub) <= len(s) invariant 0 <= i invariant r == cnt(s, sub, i)
```

Good:

```
invariant 0 <= i   invariant i == 0 or i + len(sub) <= len(s) + 1   invariant r == cnt(s, sub, i)
```

### 7. Nonlinear result: put the closed form in the invariants and do not divide (0 to 4)

Bad:

```
invariant s == oddsum(i - 1) ... r := s / c;
```

Good, beside the invariants above:

```
invariant c == i / 2   invariant s == c * c ... r := c;
```

The same invariants, but ending in `r := s / c`, reached only 1.

### 8. An inner loop repeats what the outer loop knows (1 to 4; 2 to 3; 1 to 2)

Verus, F* and SPARK may forget facts that the inner invariants do not say.

Bad:

```
while j < n invariant i + 1 <= j and j <= n invariant r == total(a, i) + row(a, i, j)
```

Good: the same, plus `invariant 0 <= i and i < n`, and `len(b) == m` and
`forall k .. b[k] == ..` if they are used.

### 9. A digit or "there is a k" property: define it by recursion (0 to 3, with the lemma of rule 10)

Bad:

```
ensures exists k in [0, f + 1) . r * pow(10, k) <= f and f < (r + 1) * pow(10, k)
```

Good:

```
spec fun lead(x: int): int decreases x = if x < 10 then x else lead(x / 10)
ensures r == lead(f)
invariant lead(d) == lead(f)
```

The loop does `d := d / 10`.

Only when the two mean the same (here because `1 <= r <= 9`).

### 10. Use a lemma when a fact needs induction (0 to 3, twice)

Signs: the fact is about a recursive function for every n (its length, sign,
closed form) and no loop carries it.

Bad, since nobody knows `len(rv(x)) == len(x)`:

```
r := s + rv(s[0..k]);
```

Good:

```
lemma rv_len(x: seq) ensures len(rv(x)) == len(x) decreases len(x) { if len(x) > 0 { rv_len(x[1..len(x)]); } }
rv_len(s[0..k]); r := s + rv(s[0..k]);
```

Frama-C refuses the slice as a lemma argument.

Bad, asking whether `fact(n) >= 1`:

```
var d: int := f; while d >= 10 invariant d >= 1 ...
```

Good:

```
lemma fact_pos(n: int) requires n >= 0 ensures fact(n) >= 1 decreases n { if n > 0 { fact_pos(n - 1); } }
fact_pos(n);
```

The call stands before the loop.

Lemmas go after the spec functions and before the body. A lemma body has only
`if`, `assert` and lemma calls.

## Choosing invariants

- Start from each `ensures` and replace the end of the range by the loop
  index: `ensures r == f(s, len(s))` gives `r == f(s, i)`.
- Then add the index bounds, `len(r) == i` for a built sequence, and one line
  for each extra variable (`i > 0 ==> m == pmax(s, i - 1)`).
- One fact per invariant line. Every `while` needs `decreases`; a `for`
  takes none. The two did equally well.
- `max(a, b)` is fine; writing it as if/else did not help.

## What which prover refuses, and what to write instead

Each row was checked by translating a small task for the named provers. A
translation that is not refused may still go unproved.

| Construct | Refused by | Write instead |
|---|---|---|
| comprehension in a spec fun | F*, SPARK, Frama-C, Rocq; Lean when it runs over a seq | recursive spec fun (rule 4) |
| comprehension in a contract | Frama-C | recursive spec fun (rule 4) |
| filtered comprehension | Frama-C, Rocq | recursive spec fun, loop with `if` |
| quantifier inside a spec fun that the body or a contract uses | Lean, Rocq, Frama-C | recursion: "not seen" is `occn(s, s[i], i) == 0` |
| `fold(..)` | F*, SPARK, Frama-C, Rocq | recursive spec fun and a loop |
| a while loop inside an if | F*, Lean, Rocq | lemmas instead of the helper loop; keep loops outside `if` |
| a seq local assigned after its declaration | Frama-C | avoid where a number will do |
| a spec fun with a seq parameter, called in the body | Frama-C | still worth it (rule 3) |
| a slice as a lemma argument | Frama-C | pass the whole seq and an index |
| spec fun returning `seq<seq>` | F*, Frama-C, Rocq | no way found |
| `tostr` | F* | no way found |
| `real` | Verus, Lean, Frama-C, Rocq | `int`, if the problem allows |
| `seq<real>` | all but Dafny | no way found |
| seq of pairs, `sort_by` over it | F*, Lean, SPARK, Frama-C, Rocq | no way found |

## Before you answer

- Every spec fun: what does it do for `n = -1`, `n = len + 1`, an empty
  sequence? It must still be defined.
- Every loop: both bounds on the index; inner loops restate the outer facts.
- A quantifier after "and" needs parentheses: `a and (forall j in [0, i) . p(j))`.
