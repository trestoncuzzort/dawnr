t 1
task mem_two_steps(vals: table, nexts: table<ref>, p: ref, v: int) returns (done: bool)
  modifies vals
  requires p != null
  requires nexts[p] != null
  ensures vals[nexts[p]] == v
  ensures unchanged vals except nexts[p]
  ensures done
{
  vals[nexts[p]] := v;
  done := true;
}
