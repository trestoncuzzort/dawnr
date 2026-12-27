t 1
task mem_list_set_all(vals: table, nexts: table<ref>, h: ref, q: ref, path: seq<ref>) returns (steps: int)
  modifies vals
  requires forall k in [0, len(path)) . path[k] != null
  requires forall a in [0, len(path)) . forall b in [0, len(path)) . a != b ==> path[a] != path[b]
  requires forall k in [0, len(path) - 1) . nexts[path[k]] == path[k + 1]
  requires len(path) == 0 or nexts[path[len(path) - 1]] == null
  requires len(path) == 0 ==> h == null
  requires len(path) > 0 ==> h == path[0]
  ensures forall j in [0, len(path)) . vals[path[j]] == 0
  ensures unchanged vals except in path
  ensures steps == len(path)
{
  var p: ref := h;
  steps := 0;
  while p != null
    invariant 0 <= steps and steps <= len(path)
    invariant p == (if steps < len(path) then path[steps] else null)
    invariant forall j in [0, steps) . vals[path[j]] == 0
    invariant unchanged vals except in path[0..steps]
    decreases len(path) - steps
  {
    vals[p] := 0;
    p := nexts[p];
    steps := steps + 1;
  }
}
