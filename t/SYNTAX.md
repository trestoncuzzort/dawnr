# t: the complete syntax

Everything a t task can say, in one place. [`SPEC.md`](SPEC.md) is normative:
it carries the semantics, the definedness rules, and the twin selection. This
page is the grammar with examples, for writing a task by hand. How to
write a task so that more provers accept it is in
[`WRITING-T.md`](WRITING-T.md).

A t program **is** its JSON abstract syntax tree, and since 2026-09-04 that
tree also has a surface syntax: [`surface.py`](surface.py) parses the
`written:` notation below into the AST and prints the AST back out. The
absence was deliberate while it lasted, and it ended on the terms it was
stated on. A surface syntax needs a verified parse-print round trip before
its proofs mean anything, because a parser and a printer that disagree prove
things about a program nobody wrote. `python3 t/surface.py --check` checks
and counts:

- `parse(print(t)) == t` on every task, compared as canonical JSON.
  The corpus is the 122 committed tasks in `tasks/` plus
  `fuzz_lower.build_corpus` over seeds 1 through 7, less those that
  `check_wf` rejects for carrying constructs t does not have.
- `print(parse(text)) == text` on all of them, so every task has exactly one
  normal form in the notation.
- The **examples on the `written:` lines of this page parse, unedited**,
  to the JSON they sit beside (some lines carry more than one, separated by
  `·`). That is what makes this grammar the documented notation rather than
  a new one that resembles it.
- **100000 of 100000** random ASTs drawn from the grammar itself round trip
  (`--fuzz 20000`, seeds 1 through 5). That instrument samples the grammar
  instead of t's semantics, so it reaches shapes no corpus generator emits,
  and it is what found the only real defect this syntax had: `neg` of an `at`
  whose base is a literal printed as `-18[false]`, which reparses as `at` of
  the literal `-18`. A corpus cannot contain what its generators cannot
  build, so that instrument stays.

The notation is sugar and nothing more. It adds, removes and reinterprets no
construct; there is nothing it can say that the JSON cannot already say, and
nothing the JSON says that it drops. The full surface grammar is in
`surface.py`'s module docstring, beside the two places where the obvious
notation would have lost information: a negative literal `-5` against `neg`
of a literal `-(5)`, and the n-ary arity of `and`/`or`, where `a and b and c`
is the 3-ary node and `(a and b) and c` is not.

## The whole grammar

```ebnf
Task     ::= { "t": 0|1, "name": Id,
               "params":  [ {"name": Id, "type": Type}* ],
               "returns": [ {"name": Id, "type": Type} ],          (* exactly one *)
               "requires": [ Expr* ],           (* conjoined; [] = true *)
               "ensures":  [ Expr+ ],           (* conjoined; non-empty *)
               "gate"?: "quantifiers"|"loops"|"recursion",
               "spec_funs"?: [ SpecFun* ],      (* v1 *)
               "methods"?: [ Method* ],         (* v1, since 2026-09-26; SPEC.md "Methods (v1)" *)
               "lemmas"?: [ Lemma* ],           (* v1, since 2026-09-27; SPEC.md "Lemmas (v1)" *)
               "decreases"?: Expr,              (* v1; required iff body self-calls *)
               "datatypes"?: [ Datatype* ],     (* v1, since 2026-09-27; SPEC.md "Datatypes (v1)" *)
               "body": [ Stmt+ ] }              (* every path ends in assign *)

Datatype ::= {"name": Id, "ctors": [ Ctor+ ]}         (* v1, since 2026-09-27 *)
Ctor     ::= {"name": Id,
              "fields"?: [ {"name": Id, "type": "int" | "bool" | "seq" | {"datatype": Id}}+ ]}
                                                       (* fields: v2, since 2026-10-07, SPEC.md "Datatypes
                                                          (v2): fields"; a v1 constructor has no "fields";
                                                          a datatype field: v3, "Datatypes (v3): recursion",
                                                          its own datatype or one declared before it *)

Type     ::= "int" | "bool" | "seq"             (* seq: v1; a return and local type since 2026-09-09; the seq of ints *)
           | {"map": [Type, Type]}                 (* map<K, V>; since 2026-10-06, SPEC.md "Maps (v1)" *)
           | {"seq": Type}                      (* a seq of any element type, written seq<T> (SPEC.md "Compositional types
                                                   (v1)", 2026-10-06); {"seq": "seq"} is seq<seq>, as since 2026-09-10;
                                                   {"seq": "int"} is not a spelling: that type is "seq" *)
           | {"pair": [Type, Type]}             (* v1, since 2026-09-10; written (T1, T2); any two types since 2026-10-06 *)
           | {"tuple": [Type, Type, Type+]}     (* three or more components, written (T1, ..., Tn); since 2026-10-06 *)
           | "set"                              (* v1, since 2026-09-27; a finite set of ints; SPEC.md "Finite sets" *)
           | {"set": Type}                      (* a set of any element type, written set<T>; since 2026-10-06;
                                                   {"set": "int"} is not a spelling: that type is "set" *)
           | {"datatype": Id}                   (* v1, since 2026-09-27; Id names one of the task's own
                                                   "datatypes" declarations; SPEC.md "Datatypes (v1)" *)
           | "real"                             (* an exact rational, never floating point; since 2026-10-06;
                                                   SPEC.md "Exact rationals (v1)" *)
           | "float" | "float32"                (* IEEE-754 binary64 and binary32; SPEC.md "Floats (v1)" *)
           | "array"                            (* a seq of ints passed by reference; SPEC.md "Heap (v1)" *)
           | "ref" | "table"                    (* SPEC.md "Memory (v1)": an address, and a map from refs to ints *)
           | {"table": "ref"}                   (* written table<ref>: a map from refs to refs *)

Expr     ::= {"int": integer}                   (* mathematical integer *)
           | {"rat": [integer, integer]}        (* the rational n / d in lowest terms, d >= 1 and of the form 2^a 5^b;
                                                   written as a finite decimal, 1.5, 0.125, 3.0, -2.5; since 2026-10-06 *)
           | {"bool": true|false}                                        (* v1 *)
           | {"null": true}                                              (* the ref that addresses nothing *)
           | {"old": Expr}                                               (* the entry state; SPEC.md "Heap (v1)" *)
           | {"unchanged": {"table": Id, "except": [Expr+]}}             (* or "in": Expr; SPEC.md "Memory (v1)" *)
           | {"var": Id}
           | {"op": Op, "args": [Expr+]}
           | {"ite":    {"cond": Expr, "then": Expr, "else": Expr}}      (* v1 *)
           | {"forall": {"var": Id, "lo": Expr, "hi": Expr, "body": Expr}}  (* v1 *)
           | {"forall": {"var": Id, "in": Expr, "body": Expr}}         (* since 2026-10-07, SPEC.md "Quantifiers
                                                                           over a collection": written forall x in S . P,
                                                                           S a set or seq: a name, a call or (Expr) *)
           | {"exists": {"var": Id, "lo": Expr, "hi": Expr, "body": Expr}}  (* v1 *)
           | {"call":   {"fun": Id, "args": [Expr*]}}                    (* v1 *)
           | {"ctor":   {"dtype": Id, "name": Id, "args": [Expr*]}}      (* v1, since 2026-09-27; written D.C or
                                                                           D.C(a, ...): one arg per field (v2) *)
           | {"field":  {"of": Expr, "name": Id}}                        (* v2, since 2026-10-07; written e.f *)
           | {"match":  {"scrutinee": Expr,                              (* v1, since 2026-09-27; written
                         "arms": [ {"ctor": Id, "binders": [Id*], "body": Expr}+ ]}}  (*   case e {C1=>e1, ...} *)
           | {"comp":   {"var": Id, "seq": Expr, "cond": Expr, "body": Expr}}        (* since 2026-10-06, SPEC.md
           | {"comp":   {"var": Id, "lo": Expr, "hi": Expr, "cond": Expr, "body": Expr}}  "Comprehensions (v1)";
                                                                           written [body for var in seq if cond] and
                                                                           [body for var in [lo, hi) if cond]; `if cond`
                                                                           omitted is "cond": {"bool": true} *)
           | {"lam":    {"vars": [Id] | [Id, Id], "body": Expr}}         (* since 2026-10-06, SPEC.md "Higher-order
                                                                           calls (v1)"; written x => e and (a, x) => e;
                                                                           ONLY as the function argument of fold, sort_by,
                                                                           max_by, min_by *)

Op       ::= "+" | "-" | "*" | "neg"            (* neg unary *)
           | "div" | "mod"                     (* v1; written / and %; Euclidean on ints; "div" on two reals is exact
                                                   division, undefined at 0.0 (since 2026-10-06); "mod" is int-only *)
           | "toreal" | "floor" | "ceil"       (* since 2026-10-06; written real(x), floor(x), ceil(x): int -> real,
                                                   real -> int, real -> int; SPEC.md "Exact rationals (v1)" *)
           | "min" | "max" | "abs" | "sum"     (* since 2026-10-06, SPEC.md "The library (v1)"; written as calls,
           | "any" | "all" | "toset"             (* since 2026-10-06, SPEC.md "Reductions (v1)": any(s)/all(s) on a
                                                   seq<bool>, toset(s) the set of a seq's elements; max(s)/min(s) of
                                                   one argument the largest/smallest element of a non-empty seq *)
           | "float" | "float32" | "sqrt" | "isint" | "toint"   (* SPEC.md "Floats (v1)" and "The string library (v2)"; calls *)
           | "gcd" | "pow" | "isqrt" | "rev"      min(a, b) ... rev(s), resolved by name after parsing: a declared
           | "sort"                               ("sort": SPEC.md "Sorting (v1)", the same day: the sorted permutation)
           | "fold" | "sort_by" | "max_by" | "min_by"   (* since 2026-10-06, SPEC.md "Higher-order calls (v1)":
                                                   fold(f, init, s), sort_by(s, key), max_by(s, key), min_by(s, key) *)
                                                   spec_fun/method/helper of the same name shadows the library;
                                                   "in" with a seq on the right is membership in a seq *)
           | "==" | "!=" | "<" | "<=" | ">" | ">="
           | "and" | "or" | "not" | "implies"   (* and/or n-ary, short-circuit *)
           | "len" | "at"                       (* v1, seq only *)
           | "update" | "fill"                  (* v1; written s[i := v] and seq(n, v) *)
           | "seq" | "slice"                    (* v1; written [a, b] (any arity, [] empty) and s[a..b];
                                                   "+" on two seqs is concatenation; s[a..b..k] is sugar for a
                                                   comprehension, since 2026-10-06 *)
           | "pair" | "fst" | "snd"             (* v1, since 2026-09-10; written (e1, e2), p.0, p.1; .0 and .1 on a
                                                   tuple too, since 2026-10-06 *)
           | "tuple" | "proj"                   (* since 2026-10-06; written (e1, ..., en) at n >= 3, and e.k for k >= 2
                                                   (proj's second argument is the literal k) *)
           | "mapdisp" | "keys" | "remove"      (* since 2026-10-06, SPEC.md "Maps (v1)"; written map[k := v, ...]
                                                   (map[] empty), keys(m), remove(m, k); at/update/in/len take a
                                                   map too, by the operand's type *)
           | "set" | "in" | "card"              (* v1, since 2026-09-27; written {e1, ..., en} (any arity, {} empty),
           | "union" | "inter" | "diff"         x in s, card(s), union(s, t), inter(s, t), setminus(s, t);
                                                   SPEC.md "Finite sets" -- the AST tag is "diff", the surface
                                                   word is "setminus" since 2026-09-27 (same day): "diff" is a
                                                   common variable/return name and colliding with it broke
                                                   4 corpus documents and 5 lifted tasks *)
           | "split"                            (* v1, since 2026-09-11; seq -> seq<seq>, arity 1 or 2;
                                                   written s.split() and s.split(c) *)
           | "join" | "tostr" | "count" | "find"
           | "strip" | "lstrip" | "rstrip" | "replace"
           | "lower" | "upper"
           | "isdigit" | "isalpha" | "isupper" | "islower"
           | "startswith" | "endswith"          (* v1, since 2026-09-11: the string library
                                                   (SPEC.md "The string library"); written
                                                   sep.join(rows), tostr(n), s.count(t), s.find(t),
                                                   s.strip()/s.lstrip()/s.rstrip(), s.replace(t, u),
                                                   s.lower(), s.upper(), s.isdigit(), s.isalpha(),
                                                   s.isupper(), s.islower(), s.startswith(t),
                                                   s.endswith(t) *)

Stmt     ::= {"assign": [Id, Expr]}
           | {"if":    {"cond": Expr, "then": [Stmt*], "else": [Stmt*]}}
           | {"var":   {"name": Id, "type": Type, "init": Expr}}            (* v1 *)
           | {"return": [Id, Expr]}                 (* v1; written `return Expr;`; ends the task *)
           | {"while": {"cond": Expr,
                        "invariants": [Expr*],
                        "decreases": Expr,      (* required on every loop; a `for` in the notation is this
                                                   while with the bounds and decreases supplied (SPEC.md "Loops
                                                   as sugar (v1)", 2026-10-06) *)
                        "body": [Stmt+]}}                                   (* v1 *)
           | {"lemma": {"name": Id, "args": [Expr*]}}  (* v1; written `L(a, b);`; a no-op at run time *)
           | {"break": true}                       (* since 2026-10-06; written `break;`; leaves the innermost loop *)
           | {"continue": true}                    (* since 2026-10-06; written `continue;`; back to the loop's head *)
           | {"aset": [Id, Expr, Expr]}            (* written a[i] := e; a table or array, at one index; SPEC.md "Memory (v1)" *)
           | {"par": {"var": Id, "lo": Expr, "hi": Expr, "invariants": [Expr*], "body": [Stmt*]}}
                                                   (* parallel for i in [lo, hi); SPEC.md "Concurrency (v1)" *)

SpecFun  ::= {"name": Id,
              "params": [ {"name": Id, "type": Type}* ],       (* any type since 2026-10-06 *)
              "result": Type,                   (* any type since 2026-10-06 ("seq" since 2026-09-27) *)
              "decreases"?: Expr,               (* int-valued over the params; required iff the body self-calls (2026-10-13) *)
              "body": Expr}                     (* may call itself and EARLIER spec_funs *)

Method   ::= {"name": Id, "params": [ {"name": Id, "type": Type}* ],
              "returns": [ {"name": Id, "type": Type} ],          (* exactly one *)
              "requires": [ Expr* ], "ensures": [ Expr+ ],
              "decreases"?: Expr,               (* required iff the body self-calls *)
              "body": [ Stmt+ ]}                (* calls spec_funs, EARLIER methods, itself *)
              (* written `method m(a: int) returns (b: int) requires .. ensures .. { .. }`
                 between the task's clauses and its body. A method call is only the
                 whole right-hand side of an assign or var init, with call-free
                 arguments (Dafny reference manual 8.5.2); a caller knows only the
                 callee's contract. *)

Lemma    ::= {"name": Id, "params": [ {"name": Id, "type": Type}* ],
              "requires": [ Expr* ], "ensures": [ Expr+ ],
              "decreases"?: Expr,               (* required iff the body calls the lemma itself *)
              "body": [ LemmaStmt* ]}           (* its proof; may be empty *)
LemmaStmt ::= {"if": {"cond": Expr, "then": [LemmaStmt*], "else": [LemmaStmt*]}}
           | {"lemma": {"name": Id, "args": [Expr*]}}   (* an EARLIER lemma, or itself *)
           | {"assert": Expr}                            (* written `assert e;`; a proof step *)
              (* written `lemma l(a: int) requires .. ensures .. decreases .. { .. }`
                 between the task's clauses and its body, Dafny's lemma (reference
                 manual 6.3.3) with no return. A lemma is called only as a
                 statement; its arguments call no method. *)

Id       ::= [A-Za-z][A-Za-z0-9_]*
```

`"t": 0` restricts this to: int type only, the v0 `Expr`/`Stmt` rows (no
bool/ite/forall/exists/call, no var/while), no `gate`/`spec_funs`/`decreases`.
Every v0 task is valid v1, byte for byte.

## Each construct, by example

### Literals, variables, operators (v0)

```json
{"op": "implies", "args": [{"op": "<", "args": [{"var": "x"}, {"int": 0}]},
                           {"op": "==", "args": [{"var": "r"}, {"op": "neg", "args": [{"var": "x"}]}]}]}
```
written: `x < 0 ==> r == -x`

Integers are **mathematical**: unbounded, no overflow, in every backend or
that backend abstains. Division and modulo are `div` and `mod` since 2026-09-08, Euclidean and undefined at a zero divisor (SPEC.md "Division and modulo"); a column whose native operator differs defines them in its own terms.

### Assignment and if (v0)

```json
{"if": {"cond": {"op": ">=", "args": [{"var": "x"}, {"int": 0}]},
        "then": [{"assign": ["r", {"var": "x"}]}],
        "else": [{"assign": ["r", {"op": "neg", "args": [{"var": "x"}]}]}]}}
```
written: `if x >= 0 { r := x } else { r := -x }`

Since 2026-10-06 the `else` may be omitted: `if c { s }` is the `if` with
an empty `else` (the AST's `"else": []`), and the printer writes it back
without the clause.

### Sequences and quantifiers (gate 1)

```json
{"op": "len", "args": [{"var": "s"}]}
{"op": "at",  "args": [{"var": "s"}, {"var": "i"}]}
{"forall": {"var": "i", "lo": {"int": 0}, "hi": {"op": "len", "args": [{"var": "s"}]},
            "body": {"op": ">=", "args": [{"var": "r"},
                     {"op": "at", "args": [{"var": "s"}, {"var": "i"}]}]}}}
```
written: `len(s)` · `s[i]` · `forall i in [0, len(s)) . r >= s[i]`

Ranges are half-open `[lo, hi)`; an empty range makes `forall` true and
`exists` false. `s[i]` is **defined only for `0 <= i < len(s)`**, and the
definedness rules in SPEC.md say whose job it is to guard it. A lowering
that silently totalizes `at` is wrong. Quantifiers are bounded by design.
`seq` is a value: no aliasing, no mutation, no heap. Since 2026-09-09
(SPEC.md "Sequences as values") a `seq` is also a return and local type,
`s[i := v]` is the functional update (`{"op": "update", "args": [s, i, v]}`,
defined only for `0 <= i < len(s)`), `seq(n, v)` builds `n` copies of `v`
(`{"op": "fill", "args": [n, v]}`, defined only for `n >= 0`), and `==` on
two seqs is extensional. `tasks/swap.json` and `tasks/reverse.json` are
the committed examples: `r := s[i := s[j]]; r := r[j := tmp];` and
`r := seq(len(s), 0); ... r := r[i := s[len(s) - 1 - i]];`.

Since the same evening (SPEC.md "Sequences: literals, concatenation,
slices"):

```json
{"op": "seq",   "args": [{"int": 3}, {"var": "x"}]}
{"op": "seq",   "args": []}
{"op": "+",     "args": [{"var": "s"}, {"op": "seq", "args": [{"var": "x"}]}]}
{"op": "slice", "args": [{"var": "s"}, {"int": 1}, {"op": "len", "args": [{"var": "s"}]}]}
```
written: `[3, x]` · `[]` · `s + [x]` · `s[1..len(s)]`, also `s[1..]`

A literal takes any number of int elements, `[]` being the empty seq. `+`
on two seqs is concatenation, the same operator name as on ints, chosen by
the types of its operands exactly as `==` is; a `+` across the two types
is ill-formed. `s[a..b]` is the slice with elements `a` to `b - 1`,
**defined only for `0 <= a <= b <= len(s)`**; the notation also accepts
`s[a..]` for `s[a..len(s)]` and `s[..b]` for `s[0..b]`, and prints the
three-argument form back. `tasks/tail.json` (`r := s[1..];`) and
`tasks/filter_pos.json` (`r := r + [s[i]];` inside a loop) are the
committed examples.

Since 2026-10-06 (SPEC.md "Stepped slices (v1)"), `s[a..b..k]` with `k` a
positive literal is the stepped slice: every `k`-th element of `s[a..b]`
from its first, Python's `s[a:b:k]`. It is sugar for the range
comprehension `[s[a..b][k * i] for i in [0, (len(s[a..b]) + k - 1) / k)]`
(`i` the first of `i`, `j`, `k`, `i2`, ... that occurs nowhere in the
program), the AST carries only the comprehension, and the printer writes
the comprehension back. Both bounds are written. A step of 0, a negative
step (Python's reversal, `rev(s)` in t) and a variable step are refused by
name. `tasks/every_other.t` (`r := s[0..len(s)..2];`) and
`tasks/odd_positions.t` (`r := s[1..len(s)..2];`) are the committed
examples.

Since 2026-09-09 (SPEC.md "Strings as sequences of code points (v1)"), two
more literal forms are sugar the parser expands and the printer never
emits:

```json
{"int": 97}
{"op": "seq", "args": [{"int": 97}, {"int": 98}, {"int": 99}]}
```
written: `'a'` · `"abc"`

A character is its Unicode code point, an int in `[0, 1114111]`; a string
is a `seq` of code points, `""` being the empty seq. Both forms accept the
escapes `\n` `\t` `\r` `\0` `\'` `\\`, a string also `\"`, and either can
spell a code point by its hex value as `\u{H...H}`, 1 to 6 hex digits. The
printer always emits ints and seq literals, never quotes, so `'a'` prints
as `97` and `"abc"` as `[97, 98, 99]`.

### Pairs (v1)

```json
{"op": "pair", "args": [{"var": "a"}, {"var": "b"}]}
{"op": "fst",  "args": [{"var": "p"}]}
{"op": "snd",  "args": [{"var": "p"}]}
{"var": {"name": "r", "type": {"pair": ["int", "int"]},
         "init": {"op": "pair", "args": [{"var": "x"}, {"var": "y"}]}}}
```
written: `(a, b)` · `p.0` · `p.1` · `var r: (int, int) := (x, y);`

Since 2026-09-10 (SPEC.md "Pairs (v1)"), a pair is a value: `{"pair": [T1,
T2]}`, each of `T1`, `T2` one of `int`, `bool`, `seq`, written `(int,
int)` or `(bool, seq)`, usable as a param, return or local type. `(e1,
e2)` builds one; `p.0` and `p.1` project, both always defined on a pair.
`==` and `!=` on two pairs of the same type are componentwise, the same
polymorphic operator as on two ints, two bools or two seqs; a `==` across
two DIFFERENT pair types is ill-formed, as is any of `< <= > >=` on a
pair, since a pair has no order. `(e)` alone, no comma, is still grouping,
never a pair. Not in v1: a pair of pairs, a seq of pairs, a pair of three.
`tasks/divmod_pair.json` (`r := (x div y, x mod y);`, loop-free) and
`tasks/min_max.json` (a loop keeping both bounds in one pass, `r :=
(lo, hi);` after it exits) are the committed examples. The twin ladder's
WRONG-VAR rung gained one move for this construct: it also swaps a
`pair`'s two components, and swaps `fst` for `snd` in a projection.

### Finite sets (v1)

```json
{"op": "set",   "args": [{"int": 1}, {"var": "x"}]}
{"op": "in",    "args": [{"var": "x"}, {"var": "s"}]}
{"op": "card",  "args": [{"op": "union", "args": [{"var": "s"}, {"var": "u"}]}]}
{"var": {"name": "d", "type": "set",
         "init": {"op": "diff", "args": [{"var": "s"}, {"var": "u"}]}}}
```
written: `{1, x}` · `x in s` · `card(union(s, u))` · `var d: set := setminus(s, u);`

Since 2026-09-27 (SPEC.md "Finite sets (v1)"), a finite set of ints is a
value: the type `set`, usable as a param, return or local type. `{e1, ...,
en}` builds one (duplicates collapse, `{}` is the empty set), `x in s` is
membership, `card(s)` the number of elements, `union(s, u)`, `inter(s, u)`
and `setminus(s, u)` the three operations, all six total (`setminus` since
2026-09-27, same day: `diff` collided with a common variable/return name;
the AST op tag is still `"diff"`, unchanged). The operations are
written by name, never as `+`, `*` or `-`, so the notation needs no type
to read them back. `==` and `!=` on two sets are extensional; `< <= > >=`
stay int-only (no subset operator; `card(setminus(s, u)) == 0` says it). `in`
sits at the comparison level and does not chain. Not in v1: a set of
bools, seqs or pairs, a set inside a pair or a seq, a set-typed spec_fun
parameter or result, a set as a quantifier's range, and the comprehension.

### Maps (v1)

```json
{"var": {"name": "m", "type": {"map": ["int", "int"]}, "init": {"op": "mapdisp", "args": [{"int": 1}, {"int": 2}]}}}
{"op": "at",     "args": [{"var": "m"}, {"var": "k"}]}
{"op": "update", "args": [{"var": "m"}, {"var": "k"}, {"var": "v"}]}
{"op": "in",     "args": [{"var": "k"}, {"var": "m"}]}
{"op": "keys",   "args": [{"var": "m"}]}
{"op": "remove", "args": [{"var": "m"}, {"var": "k"}]}
```
written: `var m: map<int, int> := map[1 := 2];` · `m[k]` · `m[k := v]` · `k in m` · `keys(m)` · `remove(m, k)`

Since 2026-10-06 (SPEC.md "Maps (v1)"), a finite map is a value: the type
`map<K, V>` (both written; `K` any type with equality, `V` any type), a
parameter, return or local type. `map[k1 := v1, ..., kn := vn]` builds one
(`map[]` the empty map; of two equal keys the rightmost wins), `m[k]` is
the lookup (defined only for `k in m`), `m[k := v]` the update, `k in m`
membership, `len(m)` the number of keys, `keys(m)` the domain as a set,
`remove(m, k)` the map without `k`. `at`, `update`, `in` and `len` are the
same operators seqs have, read by type; `keys` and `remove` are library
names (a declared name shadows them). `==` and `!=` on two maps are
extensional. No order, no iteration: a quantifier ranges over `[lo, hi)`.
`tasks/lookup_or.t`, `tasks/put_key.t` and `tasks/index_map.t` are the
committed examples.

### Datatypes (v1)

```json
{"datatypes": [{"name": "Color", "ctors": [{"name": "Red"}, {"name": "Green"}]}]}
{"ctor": {"dtype": "Color", "name": "Red", "args": []}}
{"match": {"scrutinee": {"var": "c"}, "arms": [
    {"ctor": "Red", "binders": [], "body": {"bool": true}},
    {"ctor": "Green", "binders": [], "body": {"bool": false}}]}}
```
written: `datatype Color = Red | Green` · `Color.Red` ·
`case c { Red => true, Green => false }`

Since 2026-09-27 (SPEC.md "Datatypes (v1)"), a datatype is a value type
declared once per task, before the `t N` line: `datatype D = C1 | C2 |
...`, a name and a non-empty ordered list of constructor names (this
landing: enumerations only, a constructor carries no fields). The type
`{"datatype": D}` names one of the task's own declarations, usable as a
param, return or local type. `D.C` builds the value of constructor `C`
(the AST's `ctor` form always carries `"args": []` this landing); `==`/
`!=` are structural, the same polymorphic operator every other value type
already has. `case e { C1 => e1, C2 => e2, ... }` is the AST's `match`
form, total: check_wf refuses one that does not cover every constructor
of `e`'s own datatype exactly once. The keyword is `case`, not Dafny's own
`match` (SPEC.md's own words): `tasks/probe_names_fstar.t` and
`tasks/probe_names_lean.t` deliberately use `match` as an ordinary t
PARAMETER name (proving F*'s and Lean's own reserved words do not leak
into t), so reserving it in t's own grammar would break that exact
probe -- the same reasoning that gave finite-set difference the surface
spelling `setminus` over the AST's own `diff`. Since 2026-10-06 any `Name.Name` parses as a constructor value, so that the grammar (`t.gbnf`) and the parser agree; a name that is not a declared datatype is `check_wf`'s refusal, by name. The twin ladder's `SWAP-CTOR`
move (SPEC.md "The twins" note in "Datatypes (v1)") swaps two of a
match's arms. Not in v1: a datatype as a pair/seq/set component or a
spec_fun's own type, field-carrying constructors (records), more than one
constructor with fields (non-recursive sums), and a recursive constructor
(permanently out of scope for now).

### Datatypes (v2): fields

```json
{"datatypes": [{"name": "Shape", "ctors": [
    {"name": "Circle", "fields": [{"name": "r", "type": "int"}]},
    {"name": "Rect", "fields": [{"name": "w", "type": "int"}, {"name": "h", "type": "int"}]},
    {"name": "Dot"}]}]}
{"ctor": {"dtype": "Shape", "name": "Rect", "args": [{"int": 2}, {"int": 3}]}}
{"field": {"of": {"var": "s"}, "name": "w"}}
```
written: `datatype Shape = Circle(r: int) | Rect(w: int, h: int) | Dot` ·
`Shape.Rect(2, 3)` · `s.w` · `case s { Circle(r) => r, Rect(w, h) => w * h, Dot => 0 }`

Since 2026-10-07 (SPEC.md "Datatypes (v2): fields"), a constructor may
declare fields, each an int, a bool or a seq: one constructor gives a
record, and several give a non-recursive sum.
- `D.C(a, ...)` takes one argument per field, in order.
- A `case` arm binds the fields positionally, under names of its own.
- `e.f` reads a field, a postfix on any primary. It is defined iff `e`'s
  constructor declares `f`.

**Parsing.** In a task that declares datatypes, `X.y` is a constructor only
when `X` is one of them. Otherwise it is field `y` of the value `X`. In a
task that declares none, `X.y` still parses as a constructor, as on
2026-10-06, and check_wf refuses it by name.

**Not in v2:** recursive constructors (a field of a datatype type), generic
datatypes, and field update.

### Datatypes (v3): recursion

written: `datatype Tree = Leaf | Node(v: int, l: Tree, r: Tree)` ·
`spec fun total(q: Tree): int decreases q = case q { Leaf => 0, Node(v, l, r) => v + total(l) + total(r) }`

Since 2026-10-07 (SPEC.md "Datatypes (v3): recursion"), a field may have its
own datatype's type, or the type of a datatype declared before it.
- Some constructor must have no field of the datatype's own type: a base case.
- A spec function's, a lemma's or a self-recursive task's `decreases` may be a
  datatype value. A recursive call then takes a field that the arm's match bound.

### Compositional types (v1)

```json
{"var": {"name": "u", "type": {"tuple": ["int", "seq", "bool"]},
         "init": {"op": "tuple", "args": [{"var": "x"}, {"var": "s"}, {"var": "b"}]}}}
{"op": "proj", "args": [{"var": "u"}, {"int": 2}]}
{"var": {"name": "f", "type": {"seq": "bool"},
         "init": {"op": "seq", "args": [{"bool": true}, {"bool": false}]}}}
{"var": {"name": "w", "type": {"set": "seq"}, "init": {"op": "set", "args": []}}}
{"var": {"name": "q", "type": {"pair": [{"pair": ["int", "int"]}, {"seq": {"pair": ["int", "int"]}}]},
         "init": {"op": "pair", "args": [{"op": "pair", "args": [{"int": 1}, {"int": 2}]},
                                         {"op": "seq", "args": []}]}}}
```
written: `var u: (int, seq, bool) := (x, s, b);` · `u.2` ·
`var f: seq<bool> := [true, false];` · `var w: set<seq> := {};` ·
`var q: ((int, int), seq<(int, int)>) := ((1, 2), []);`

Since 2026-10-06 (SPEC.md "Compositional types (v1)"), t's types are an
algebra rather than a list: a pair holds any two types, a tuple three or
more (`(a, b, c)` builds one, `.k` projects for `k >= 2`, `.0` and `.1`
stay `fst` and `snd` on a tuple as on a pair), a seq holds any element
type at any depth (`seq<bool>`, `seq<(int, int)>`, `seq<seq<seq>>`), a set
any element type (`set<seq>` is a set of strings). The canonical spellings
stay: `seq` and `set` are the seq and set of ints and `seq<int>`,
`set<int>` are refused, so a type has one normal form. Every existing seq
and set operator is polymorphic by the static type of its operands, as
`==` and `+` already were: `at` on a `seq<T>` gives a `T`, `update` wants a
`T`, `fill(n, v)` gives the seq of `v`'s type, `in` wants `(T, set<T>)`,
and `==` is structural at every depth. `[]` and `{}` take the declared type
where one reaches them. A spec_fun's parameters and result are any type.
What does not exist is listed at the end of this page.

### Exact rationals (v1)

```json
{"var": {"name": "h", "type": "real",
         "init": {"op": "div", "args": [{"op": "+", "args": [{"var": "a"}, {"var": "b"}]}, {"rat": [2, 1]}]}}}
{"op": "div", "args": [{"op": "toreal", "args": [{"var": "n"}]}, {"rat": [3, 2]}]}
{"op": "+", "args": [{"op": "floor", "args": [{"var": "x"}]}, {"op": "ceil", "args": [{"var": "x"}]}]}
{"op": "<=", "args": [{"rat": [-1, 4]}, {"var": "x"}]}
```
written: `var h: real := (a + b) / 2.0;` · `real(n) / 1.5` · `floor(x) + ceil(x)` · `-0.25 <= x`

Since 2026-10-06 (SPEC.md "Exact rationals (v1)"), `real` is the type of
exact rationals: not floating point, no rounding anywhere, `0.1 + 0.2 ==
0.3` holds. A literal is a finite decimal with a digit on each side of the
point (`3.0`, never `3.` or `.5`); the parser reduces it to lowest terms
and the printer writes the shortest decimal back (`{"rat": [3, 2]}` is
`1.5`). A rational with no finite decimal has no literal: `1.0 / 3.0` is
an expression, and `check_wf` refuses a `rat` whose denominator is not
`2^a 5^b`. `-1.5` is the negative literal, `-(1.5)` is `neg` of the
positive one, and a decimal is never read right after a dot (`p.0.1` is
two projections). No new symbol: `+ - * neg / < <= > >= == !=` are
polymorphic by the static type of their operands, as for seqs, and an int
and a real never meet without the conversion written: `n + 1.0`, `x == 1`
and `x < 1` are ill-typed for `x: real`, `real(n) + 1.0` is not. `/` on
two reals is exact division and undefined at `0.0` (the AST op stays
`"div"`; the type decides), `%` on reals is ill-typed. `real(x)` converts
an int, `floor(x)` and `ceil(x)` convert back (the greatest int at most
`x`, the least int at least `x`); there is no `round`. A `real` goes
wherever `int` goes: a parameter, return, local, component or element
(`seq<real>`, `(real, int)`), a spec_fun's parameter or result. The twins
reach a real literal as they reach an int one (`off-by-one` on `0.5` gives
`1.5` and `-0.5`; `wrong-constant` on a real site adds `1.0`), and a
witness value is shown as `n/d`. The committed tasks are `average`,
`half_way`, `floor_ceil` and `safe_ratio`.

### The library (v1)

```json
{"op": "max", "args": [{"var": "lo"}, {"op": "min", "args": [{"var": "hi"}, {"var": "x"}]}]}
{"op": "abs", "args": [{"op": "-", "args": [{"var": "a"}, {"var": "b"}]}]}
{"op": "sum", "args": [{"var": "s"}]}
{"op": "gcd", "args": [{"var": "a"}, {"var": "b"}]}
{"op": "pow", "args": [{"var": "x"}, {"int": 3}]}
{"op": "isqrt", "args": [{"var": "n"}]}
{"op": "in", "args": [{"var": "x"}, {"var": "s"}]}
{"op": "rev", "args": [{"var": "s"}]}
```
written: `max(lo, min(hi, x))` · `abs(a - b)` · `sum(s)` · `gcd(a, b)` · `pow(x, 3)` · `isqrt(n)` ·
`x in s` (with `s: seq`) · `rev(s)` · `sort(s)` · `any(s)` · `all(s)` · `toset(s)`

Since 2026-10-06 (SPEC.md "The library (v1)" and "Sorting (v1)"), these are operators written
as calls. No new keyword: a call whose name is none of the task's own
name, its spec_funs, its methods or its inline helpers is the library
function, and a declared one shadows it (as in Python), so `abs`, `gcd`,
`max` and `rev` remain legal task and variable names. `min`, `max` and
`abs` take two ints or two reals (never mixed) and give that type; `sum`
takes a `seq` (giving an int) or a `seq<real>` (giving a real); `gcd`,
`pow` and `isqrt` are over ints, `pow(a, n)` and `isqrt(n)` undefined for
`n < 0` (an obligation `n >= 0`, as `/` owes `y != 0`); `x in s` is
membership in a seq when `s` is a seq (the set form is unchanged; the
right operand's type decides); `rev(s)` reverses any seq. `any(s)` and `all(s)` take a `seq<bool>`,
and `toset(s)` is the set of a seq's elements. The sugar `s[-k]`,
`s[a..-k]`, `s[-k..b]` for a literal `k` reads as `len(s) - k` in that
position at parse time; the AST and the printer carry the expanded form,
so it is written sugar, printed expanded, and a variable index is never
wrapped; the raw literal index `-k` (undefined on every seq) is spelled
`s[(-k)]`, which is how the printer writes an AST that holds one.

### Loops as sugar (v1)

```
for i in [a, b) invariant I { body }      for x in s invariant I { body }      for i, x in s invariant I { body }
```
written: `for i in [0, n) invariant len(r) == i { r := r + [0]; }` ·
`for i, x in s invariant 0 <= c and c <= i { if x > 0 { c := c + 1; } }` · `for x in s { if x < 0 { return true; } }`

Since 2026-10-06 (SPEC.md "Loops as sugar (v1)"), the three `for` forms
are notation only: the parser expands each to the `while` of the AST
(`var i: int := a; while i < b invariant a <= i and i <= b invariant I
decreases b - i { body; i := i + 1; }`, and over a seq `var i: int := 0;
while i < len(s) ... { var x: T := s[i]; body; i := i + 1; }` with `T` the
seq's element type and the index spelled `i_x` when `for x in s` names
none), so the checker, the twins and every lowering see a `while`, and
the printer writes the expansion. The parser refuses, by name, an
assignment to the loop variable or index in the body, a bound or sequence
that mentions a variable the body assigns, and a loop variable already in
scope. No JSON form: a `for` is the `while` it expands to.

A `continue` at the `for` body's own level expands to `i := i + 1;
continue;` (SPEC.md "Early exits (v1)", 2026-10-06), so the step is taken.

### Comprehensions (v1)

```json
{"comp": {"var": "x", "seq": {"var": "s"}, "cond": {"op": "==", "args": [{"op": "mod", "args": [{"var": "x"}, {"int": 2}]}, {"int": 0}]}, "body": {"var": "x"}}}
{"comp": {"var": "x", "seq": {"var": "s"}, "cond": {"bool": true}, "body": {"op": "*", "args": [{"int": 2}, {"var": "x"}]}}}
{"comp": {"var": "i", "lo": {"int": 0}, "hi": {"var": "n"}, "cond": {"bool": true}, "body": {"op": "*", "args": [{"var": "i"}, {"var": "i"}]}}}
```
written: `[x for x in s if x % 2 == 0]` · `[2 * x for x in s]` · `[i * i for i in [0, n)]`

Since 2026-10-06 (SPEC.md "Comprehensions (v1)"), a seq comprehension is
an expression with a bound variable, as a quantifier is: the elements of
`s` (or the ints of `[lo, hi)`) in order, those for which `cond` holds,
each mapped through `body`. The bound variable has the seq's element type
(an int over a range), scopes over `cond` and `body` only, and may not
shadow a name in scope; the result is `seq<U>` for `U` the body's type
(`seq` for an int). Definedness as a quantifier's: the seq (the bounds)
defined, `cond` at every element, `body` wherever `cond` holds. The
printer omits `if true`. No set or map comprehension.

### Higher-order calls (v1)

```json
{"op": "fold", "args": [{"lam": {"vars": ["a", "x"], "body": {"op": "+", "args": [{"var": "a"}, {"var": "x"}]}}}, {"int": 0}, {"var": "s"}]}
{"op": "max_by", "args": [{"var": "rows"}, {"lam": {"vars": ["w"], "body": {"op": "len", "args": [{"var": "w"}]}}}]}
{"op": "sort_by", "args": [{"var": "s"}, {"lam": {"vars": ["p"], "body": {"op": "snd", "args": [{"var": "p"}]}}}]}
```
written: `fold((a, x) => a + x, 0, s)` · `max_by(rows, w => len(w))` · `sort_by(s, p => p.1)`

Since 2026-10-06 (SPEC.md "Higher-order calls (v1)"), a lambda `x => e`
or `(a, x) => e` is an expression with bound parameters, as a quantifier
is, written only as the function argument of the four library calls:
`fold(f, init, s)` (a left fold, the accumulator first), `sort_by(s, key)`
(stable), `max_by(s, key)` and `min_by(s, key)` (the first extreme
element; `len(s) > 0` owed). A key gives an int or a real. A lambda's
parameters scope over its body only and may not shadow a name in scope;
a lambda in any other position is refused by the checker
(`lambda-position`), and there is no function type.

### Heap (v1): arrays by reference

```json
{"params": [{"name": "a", "type": "array"}], "modifies": ["a"]}
{"aset": ["a", {"var": "i"}, {"var": "x"}]}
{"old": {"var": "a"}}
```
written: `task f(a: array) returns (r: int) modifies a` · `a[i] := x;` · `old(a)`

Since 2026-10-07 (SPEC.md "Heap (v1)"), a task parameter may be an
`array`: a seq of ints passed by reference. Read as a value it is its
current contents (`len(a)`, `a[i]`, `a == rev(old(a))`). It is written one
element at a time by `a[i] := e;`, and only if the header names it in
`modifies`. `old(e)` is e in the task's entry state, written in an `ensures`
or a loop invariant. Two array parameters are never the same array. An
array is nothing but a task parameter (`array-param-only`).

### Refs and tables (v1)

A `ref` is an address, and `null` is the one that addresses nothing. A
`table` is a total map from refs to ints, and `table<ref>` a total map
from refs to refs. Every address has a value in every table, so a read
owes only `p != null`. The rules are in SPEC.md "Memory (v1): refs and
tables"; this section is the notation.

```t
t 1
task read_next(nexts: table<ref>, p: ref) returns (q: ref)
  requires p != null
  ensures q == nexts[p]
{
  q := nexts[p];
}
```

- A table is a parameter of a task, method, spec_fun or lemma and nothing
  else. Read it as `v[p]`, or at entry as `old(v)[p]` or `old(v[p])`. It
  is never compared, stored or assigned whole.
- A `ref` is a parameter, a local, a return, a spec_fun result or an
  element of a `seq<ref>`. `==` and `!=` compare refs and `null`. `p == 0`
  is ill-typed, since no int is a ref.
- A write is the statement `v[p] := e;`, owed `p != null`, and the header
  must name the table in `modifies v`. A method may read a table but may
  not write one.
- `unchanged v except p, q` says every other address keeps its value at
  entry, and `unchanged v except in s` says the same for every ref in the
  seq `s`. Use it in an `ensures` or a loop invariant.
- Not yet: allocation, a ref to a field or an element, tables of seqs or
  floats, a method that writes a table, and a table read inside a
  comprehension or a higher-order call.

```t
t 1
task set_val(vals: table, p: ref, v: int) returns (done: bool)
  modifies vals
  requires p != null
  ensures vals[p] == v
  ensures unchanged vals except p
  ensures done
{
  vals[p] := v;
  done := true;
}
```

### Concurrency (v1): parallel loops

```json
{"par": {"var": "i", "lo": {"int": 0}, "hi": {"op": "len", "args": [{"var": "a"}]}, "invariants": [], "body": [...]}}
```
written: `parallel for i in [0, len(a)) invariant ... { a[i] := a[i] * k; }`

Since 2026-10-07 (SPEC.md "Concurrency (v1)"), the iterations of a
`parallel for` run concurrently. Its body writes an array only at its own
element `a[i]`, reads a written array only there, assigns only its own
locals and has no `return`, `break` or `continue` (`par-race`,
`par-exit`), so every schedule computes what the sequential loop computes,
and the kernels verify that loop.

### Floats (v1): IEEE-754 binary64

```json
{"params": [{"name": "x", "type": "float"}]}
{"op": "float", "args": [{"rat": [3, 2]}]}
{"op": "sqrt", "args": [{"var": "x"}]}
{"op": "toreal", "args": [{"var": "x"}]}
```
written: `x: float` · `float(1.5)` · `sqrt(x)` · `real(x)`

Since 2026-10-07 (SPEC.md "Floats (v1)"), `float` is the IEEE double.
`+ - * /` on two floats round to nearest (ties to even) and have a value
only when it is finite. `float(x)` rounds an int or a real, `real(f)` is
a float's exact value (for stating error bounds) and `sqrt` is correctly
rounded. A float never mixes with an int or a real (`float-conv`).

`float32` is the same type at binary32, and the two sizes never mix:
`y: float32` · `float32(2.0)` · `float(y)`. Convert with `float` or
`float32` at each boundary. SPEC.md "Floats (v1): binary32" has the rules.

### Nested sequences (v1)

```json
{"var": {"name": "m", "type": {"seq": "seq"},
         "init": {"op": "seq", "args": [
             {"op": "seq", "args": [{"int": 1}, {"int": 2}]},
             {"op": "seq", "args": [{"int": 3}]}]}}}
{"op": "at", "args": [{"op": "at", "args": [{"var": "s"}, {"var": "i"}]}, {"var": "j"}]}
```
written: `var m: seq<seq> := [[1, 2], [3]];` · `s[i][j]` · `var m: seq<seq> := [];`

Since 2026-09-10 (SPEC.md "Nested sequences (v1)"), a nested seq is a
value: `{"seq": "seq"}`, written `seq<seq>`, a finite seq whose elements
are seqs of ints (the elementary `seq` is unchanged). One level only: not
in v1 are three levels, a seq of pairs, or a seq of bools/strings as a
distinct type (a string row is already a `seq`, so a `seq<seq>` holds one
directly). No new Expr forms: every existing seq operator is polymorphic
by the static type of its operands, exactly as `+` and `==` already are.
`seq` (the literal, every element a seq expression; `[]` is the empty
nested seq where the declared type says so), `len(s)` (the row count),
`at(s, i)` written `s[i]` (a row), and the chained postfix `s[i][j]` (`at`
of `at`, needing no new grammar: `Postfix` already loops over `[...]`),
`s + t` (row concatenation), `s[a..b]` (a slice of rows), `update(s, i,
r)` (row `i` replaced by the seq `r`), `fill(n, r)` (`n` copies of the row
`r`), and `==`/`!=` (extensional and recursive: same length, equal rows)
all carry over. A `+`, `update`, `fill` or literal whose element is an int
where a row is expected, or the reverse, is ill-typed. Rows are ragged by
default: t states no cross-row length equality on its own.
`tasks/swap_rows.json` (loop-free: `r := update(update(m, i, m[j]), j,
m[i])`, swapping two rows) and `tasks/row_max_len.json` (a loop keeping
the longest row length seen) are the committed examples. The twin ladder
needs no new move: OFF-BY-ONE already reaches an outer or an inner index,
WRONG-VAR already swaps two seq-typed names (nested or not, since the
comparison is on the declared type, dict equality included), and
COLLAPSE-IF and an invariant drop apply as before.

### The string library (v1)

```json
{"op": "split", "args": [{"var": "s"}]}
{"op": "split", "args": [{"var": "s"}, {"var": "c"}]}
{"op": "join",  "args": [{"var": "rows"}, {"var": "sep"}]}
{"op": "tostr", "args": [{"var": "n"}]}
{"op": "count", "args": [{"var": "s"}, {"var": "u"}]}
{"op": "replace", "args": [{"var": "s"}, {"var": "u"}, {"var": "v"}]}
{"op": "at", "args": [{"op": "split", "args": [{"var": "s"}]}, {"int": 0}]}
```
written: `s.split()` · `s.split(c)` · `sep.join(rows)` · `tostr(n)` ·
`s.count(u)` · `s.replace(u, v)` · `s.split()[0]`

The string library is 30 polymorphic seq operators over `seq` and
`seq<seq>`, each total (no new definedness obligation beyond its own
arguments'). The first 17 are SPEC.md "The string library (v1)", each
Python's own str-method semantics: `split(s)` (whitespace runs;
`seq -> seq<seq>`), `split(s, c)`
(one code point, empty rows kept; `seq, int -> seq<seq>`, two arities of
one op), `join(rows, sep)` (`seq<seq>, seq -> seq`), `tostr(n)` (`int ->
seq`, decimal digits and `-`), `count(s, t)`/`find(s, t)` (`seq, seq ->
int`), `strip`/`lstrip`/`rstrip` (`seq -> seq`), `replace(s, t, u)`
(`seq, seq, seq -> seq`), `lower`/`upper` (`seq -> seq`, ASCII only),
`isdigit`/`isalpha`/`isupper`/`islower` (`seq -> bool`, ASCII classes),
`startswith(s, t)`/`endswith(s, t)` (`seq, seq -> bool`). The notation
writes every member Python's way, a postfix `.name(...)` on its first
(receiver) argument except `tostr`, a plain function like `len`, and
`join`, whose AST order is `(rows, sep)` (the receiver is `sep`, second),
so `sep.join(rows)` prints and parses with its two arguments swapped
back; postfix chains with indexing and slicing exactly as `.0`/`.1` do
(`s.split()[0]`, `s.strip().lower()`). `tasks/word_count.json` (`r :=
len(t2.split())` over a full-length slice of `s`, twin OFF-BY-ONE on the
slice's `0` bound), `tasks/split_join.json` (the round-trip law
`[c].join(s.split(c)) == s` as an ensures on a body that rebuilds `s` by
the law, twin WRONG-VAR: `split(s, c)` becomes `split(trimmed, c)`, a
decoy `s.strip()` local) and `tasks/count_vowels.json` (a loop counting
code points against `s.count([97]) + ... + s.count([117])`, the five
lowercase vowels, twin INVARIANT-DROP) are the committed examples. No new
twin move: OFF-BY-ONE, WRONG-VAR, COLLAPSE-IF and an invariant drop reach
these bodies exactly as they reach any seq-typed one.

Since 2026-10-06 (SPEC.md "The string library (v2)"): `s.split(t)` on a
sequence separator (the second arity of `split`, by the argument's type),
`s.strip(t)`, `s.lstrip(t)`, `s.rstrip(t)` with a character set, `s.index(t)`,
`s.rfind(t)`, `s.zfill(w)`, `s.center(w)`, `s.ljust(w)`, `s.rjust(w)` (each
with an optional fill code point), `s.capitalize()`, `s.swapcase()`,
`s.title()`, `s.isspace()`, `s.isalnum()`, `s.splitlines()`,
`s.partition(t)` (a 3-tuple), and the library names `isint(s)` and
`toint(s)`. Python's semantics, exactly; `split` with an empty separator,
`index` of an absent part, `partition` with an empty separator and `toint`
of a non-integer are undefined, everything else total.

### Locals and loops (gate 2)

```json
{"var": {"name": "i", "type": "int", "init": {"int": 1}}}
{"while": {"cond": {"op": "<", "args": [{"var": "i"}, {"op": "len", "args": [{"var": "s"}]}]},
           "invariants": [ ...Expr... ],
           "decreases": {"op": "-", "args": [{"op": "len", "args": [{"var": "s"}]}, {"var": "i"}]},
           "body": [ ...Stmt... ]}}
```
written: `var i: int := 1; while i < len(s) invariant … decreases len(s) - i { … }`

`decreases` is **required on every `while`**: a t task never states a
loop it cannot bound. A `for` takes none, its range bounds it. The
`invariant` clause may be left out of either. The measure must be `>= 0`
while the guard holds and strictly decrease each iteration. Invariants are conjoined, hold on entry, are preserved, and
survive the loop together with the negated guard. The kernel discharges all
of it; t checks nothing itself.

A loop havocs **exactly the variables its body assigns**, intersected with the
names in scope at the loop. Every other variable is preserved across it, and
no invariant is needed to say so. That sentence is normative in SPEC.md rather
than a detail of one lowering: havocking every mutable name proves a different
theorem, and a task whose `ensures` rests on a variable the loop never assigns
is provable under one reading and not the other.

Since 2026-10-06 (SPEC.md "Early exits (v1)"), a loop body may hold
`break;` (leave the innermost loop; the invariants need not hold there, and
what holds after the loop on that path is the state at the break) and
`continue;` (end the iteration; the invariants and the decrease are checked
as at the end of the body), and a loop may be `while true`, which must then
hold a `break` of its own or a `return`. Neither statement may be followed
by another in its block, and neither may stand outside a loop. Written:
`while true invariant 0 <= i and i <= len(s) decreases len(s) - i { if i ==
len(s) { break; } if s[i] == 0 { break; } i := i + 1; }`.
`tasks/index_of.t`, `tasks/find_zero.t` and `tasks/count_evens_skip.t` are
the committed examples.

### Spec functions and recursion (gate 3)

```json
{"call": {"fun": "gcds", "args": [{"var": "a"}, {"var": "b"}]}}
```
written: `gcds(a, b)`

A `spec_fun` is a pure total function defined by well-founded recursion
(`ite`-expression body, its own `decreases`), usable anywhere an Expr is; its
result is an int, a bool or (since 2026-09-27, SPEC.md "Seq-valued spec_funs
(v1)") a seq of ints, and a seq-valued call is a seq expression like any
other (`len`, `at`, slice, `+`, `==`). A
task body may call **itself** (direct recursion only) if the task carries a
top-level `decreases`; the contract at the call site is the task's own
`requires`/`ensures`, which is modular reasoning with no unrolling. The spec
of a recursive task is anchored by a spec_fun (`ensures r == fact(n)`), never
by the task's own name, because a self-referential ensures would be mutated
along with the body and the flip would measure nothing.

## Scope

### Typed inline helpers (surface, v1; 2026-09-19)

After the task's clauses and before its body, declarations may mix existing
`spec fun` definitions and the following expression helpers:

```ebnf
InlineFun ::= "inline" "fun" Id "(" Params ")" ":" Type "=" Expr ";"?
```

```
t 1 task adjacent(x: int) returns (r: (int, seq))
  ensures r.0 == x + 1
  ensures r.1 == [x, x + 1]
inline fun inc(a: int): int = a + 1
inline fun singleton(a: int): seq = [a]
inline fun adjacentPair(a: int): (int, seq) =
  (inc(a), singleton(a) + singleton(inc(a)))
{ r := adjacentPair(x); }
```

Parameters and results admit every current type, including `seq`, pairs and
`seq<seq>`. Definitions see only their parameters and earlier inline helpers;
they cannot call themselves, later helpers, spec functions, or the task.
All definitions and call arguments are type-checked, including unused ones.
Task expressions and spec-function definitions can use all declared helpers.
Helper names are unique and distinct from the task and spec-function names.
`inline` is contextual: an existing variable or task named `inline` stays valid.

These are **expression templates with substitution semantics**. For example,
`inline fun keep(a: int): int = 7` makes `keep(1 / 0)` equal to `7`, because
the argument does not occur in the expanded expression. `keep(true)` still
fails typing. `inline fun safe(ok: bool, a: int): int = if ok then a else 0`
makes `safe(x > 0, 1 / x)` defined at zero. A used, unguarded partial expression
retains its definedness obligation. Quantifier binders are renamed freshly so
caller variables cannot be captured; no `requires` is added or weakened.

`surface.parse` returns the expanded, well-formed core AST. The printer emits
that expanded program, not the declarations: `parse(print(parse(source))) ==
parse(source)`. As with string literal sugar, source spelling is not retained.
The constrained grammar admits the structure; binding, typing and acyclicity
are checked during elaboration. Unsupported expanded shapes remain unsupported
by the same backends. See [the normative rules](SPEC.md#typed-inline-helpers-surface-v1)
and [the preregistered probes](https://github.com/trestoncuzzort/dawnr/blob/main/t/PREREG-inline-helpers-2026-09-19.md).

### Core scope

`requires` sees params. `ensures` sees params + returns. A body expression
sees params, returns, and locals declared above it. Invariants see all of
those. A quantifier's bound variable is fresh, scoped to its body, and may
not shadow anything.

## The twins (what makes a task count)

One deterministic rule, no configuration. A ladder of mutation operators is
tried in a fixed order, with sites inside an operator enumerated in pre-order
(statement, then into `if` branches and `while` bodies), and the first
candidate that carries a witness wins.

| rung | operator | what it breaks |
|---|---|---|
| 1 | **INVARIANT-DROP** (v1) | one invariant of one loop is deleted |
| 2 | **COLLAPSE-IF** (v0) | one `if` is replaced by its then-branch |
| 3 | **NEGATE-COND** | one `if`'s branches are swapped |
| 4 | **COMPARE-FLIP** | `<` becomes `<=`, `>` becomes `>=`, and back |
| 5 | **BOUNDARY-SWAP** | the operands of one order comparison are exchanged |
| 6 | **OFF-BY-ONE** | plus or minus 1 on one literal, `at` index, or loop bound |
| 7 | **WRONG-VAR** | one variable occurrence becomes another of the same type in scope |
| 8 | **DROP-GUARD** | one conjunct of an `if` or `while` condition is dropped |

**Every twin must carry a witness**, and that is what the ladder exists for. A
mutation is accepted only when `t/interp.py` produces one of:

- a **value witness**, an input satisfying `requires` on which the real body
  and the twin return different values, or on which the twin is undefined
  where the real body has a value; or
- a **proof witness**, a loop state satisfying `requires` and the surviving
  invariants that either falsifies `ensures` with the guard false, or breaks
  a surviving invariant in one iteration. INVARIANT-DROP's twin computes the
  same value by construction, so this is the only thing there is to measure
  about it.

No witness on any rung and the task is REFUSED, with the reason named:
`no-witness` (every mutation computes what the real body computes),
`no-input` (nothing in the bounded domain satisfies `requires`, a vacuous
precondition), `real-undefined` (the real body returns no value), or
`no-operator` (nothing to mutate). An unmeasurable twin is reported as such,
never passed off as a flip.

A task counts only when the real lowering is VERIFIED **and** the twin is
REFUTED by the actual kernel, both measured, never predicted. A twin that
verifies now says one specific thing, because the twin is known to be broken:
the spec is vacuous, or the dropped invariant's obligation is one the kernel
re-derives. The twin never touches `requires`, `ensures`, `spec_funs`, or the
`decreases` clauses that survive in the mutated body. The spec is the fixed
instrument; the body is what gets broken.

## What the notation refuses

The surface syntax is allowed to say exactly what the AST says, so these are
rejected rather than given a meaning. Each is a case where accepting would
have made the notation a second, undocumented language; `surface.py --check`
exercises each of these.

| refused | why |
|---|---|
| `x div y`, `x mod y` | written `/` and `%` at the `*` precedence, left associative; v1 only |
| a chained comparison, `a == b == c` | there is no AST node for it, and reading it as a conjunction would invent one |
| `and`/`or` at arity 1 | the AST admits it and `a and` is not a sentence; `print` raises rather than emit text that reads as a different tree |
| a keyword as a name | `len` cannot be both an operator and a spec_fun |
| **comments** | a comment has no AST node, so it cannot survive `print(parse(text)) == text`; admitting one would make the round trip conditional, and the round trip is the only reason the syntax exists |

An expression nested deeper than the parser or `check_wf` can follow is refused too, with its position: both descend
through Python's stack, and a sum of several hundred terms nests each `+` inside the next.

## Errors with a position

Since 2026-09-11 (ROADMAP 14.2 "Errors with a position", parse side), every
error `surface.py` raises while lexing or parsing text is a `SurfaceError`
carrying the offending token's `file`, `line` and `col`, and the
`production` above being parsed (SYNTAX.md's own EBNF names -- `Task`,
`Type`, `SpecFun`, `Stmt`, `Expr`, `Op`, `Id` -- or, for the two rules this
page names no production for, the heading above the rule: a char/string
literal error is filed under "Strings as sequences of code points (v1)",
and the chained-comparison refusal under "What the notation refuses").
`str(err)` reads `file:line:col: message [production]`; `surface.parse_file
(path)` reports `path` as `file`. Measured by `python3
t/test_surface_errors.py` against the committed corpus of malformed `.t`
files in `t/malformed/` (one per production, named after it) and its
manifest `t/malformed/EXPECTED.tsv`. `surface.parse(text, positions=None)`
also, when given a dict, fills it with `id(node) -> (line, col)` for every
AST dict it builds, for the well-formedness side (`check_wf`, not yet its
own module) to reuse the same positions once it exists.

## What does not exist (on purpose)

No unbounded quantifiers. No
mutation of sequences in place (a seq is a value, updated functionally); the
one heap is an array parameter written in place (SPEC.md "Heap (v1)"), with
no allocation and no aliasing. No mutual recursion, no function values
(since 2026-10-06 a lambda is only the function argument of `fold`,
`sort_by`, `max_by` and `min_by`, SPEC.md "Higher-order calls"). A character and a string are sugar over `int` and `seq`, not
their own types. `real` is the exact rational, with no rounding; since 2026-10-07 `float`
is the IEEE double beside it (SPEC.md "Floats (v1)"), and `real(f)` measures
a float against exact arithmetic. Since 2026-10-06 a pair, a tuple, a seq and a set hold
any types at any depth ("Compositional types"); a type cannot be a
function, and a `ref` is only a parameter, local, return, spec_fun result
or `seq<ref>` element (see "Refs and tables"). One return value (a tuple
return carries several).
Gates open with measurements, not intentions; see `AGREEMENT.md` for what
each kernel has actually verified.
