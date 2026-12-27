t 1
task mem_frame(vals: table, p: ref, q: ref, v: int) returns (done: bool)
  modifies vals
  requires p != null
  requires q != null
  ensures vals[p] == v
  ensures unchanged vals except p
  ensures done
{
  vals[p] := v;
  done := true;
}
