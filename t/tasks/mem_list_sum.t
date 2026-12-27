t 1
task mem_list_sum(vals: table, nexts: table<ref>, h: ref, path: seq<ref>) returns (s: int)
  requires forall k in [0, len(path)) . path[k] != null
  requires forall a in [0, len(path)) . forall b in [0, len(path)) . a != b ==> path[a] != path[b]
  requires forall k in [0, len(path) - 1) . nexts[path[k]] == path[k + 1]
  requires len(path) == 0 or nexts[path[len(path) - 1]] == null
  requires len(path) == 0 ==> h == null
  requires len(path) > 0 ==> h == path[0]
  ensures s == sumpath(vals, path, len(path))
spec fun sumpath(v: table, path: seq<ref>, n: int): int
  decreases n
= if n <= 0 or n > len(path) then 0 else (if path[n - 1] != null then sumpath(v, path, n - 1) + v[path[n - 1]] else 0)
{
  var p: ref := h;
  var i: int := 0;
  s := 0;
  while p != null
    invariant 0 <= i and i <= len(path)
    invariant p == (if i < len(path) then path[i] else null)
    invariant s == sumpath(vals, path, i)
    decreases len(path) - i
  {
    s := s + vals[p];
    p := nexts[p];
    i := i + 1;
  }
}
