t 1
task mem_push_front(vals: table, nexts: table<ref>, h: ref, n: ref, v: int) returns (head: ref)
  modifies vals, nexts
  requires n != null
  ensures head == n
  ensures vals[n] == v
  ensures nexts[n] == h
  ensures unchanged vals except n
  ensures unchanged nexts except n
{
  vals[n] := v;
  nexts[n] := h;
  head := n;
}
