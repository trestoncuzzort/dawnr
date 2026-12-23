t 1
task mem_reverse(nexts: table<ref>, h: ref, path: seq<ref>) returns (head: ref)
  modifies nexts
  requires forall k in [0, len(path)) . path[k] != null
  requires forall a in [0, len(path)) . forall b in [0, len(path)) . a != b ==> path[a] != path[b]
  requires forall k in [0, len(path) - 1) . nexts[path[k]] == path[k + 1]
  requires len(path) == 0 or nexts[path[len(path) - 1]] == null
  requires len(path) == 0 ==> h == null
  requires len(path) > 0 ==> h == path[0]
  ensures len(path) == 0 ==> head == null
  ensures len(path) > 0 ==> head == path[len(path) - 1]
  ensures forall k in [0, len(path)) . nexts[path[k]] == (if k == 0 then null else path[k - 1])
  ensures unchanged nexts except in path
{
  var prev: ref := null;
  var cur: ref := h;
  var i: int := 0;
  while cur != null
    invariant 0 <= i and i <= len(path)
    invariant cur == (if i < len(path) then path[i] else null)
    invariant prev == (if i == 0 then null else path[i - 1])
    invariant i > 0 ==> nexts[path[0]] == null
    invariant forall j in [0, i) . nexts[path[j]] == (if j == 0 then null else path[j - 1])
    invariant unchanged nexts except in path[0..i]
    decreases len(path) - i
  {
    var nxt: ref := nexts[cur];
    nexts[cur] := prev;
    prev := cur;
    cur := nxt;
    i := i + 1;
  }
  head := prev;
}
