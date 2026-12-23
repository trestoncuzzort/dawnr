t 1
task mem_swap_val(vals: table, p: ref, q: ref) returns (done: bool)
  modifies vals
  requires p != null
  requires q != null
  ensures vals[p] == old(vals[q])
  ensures vals[q] == old(vals)[p]
  ensures unchanged vals except p, q
  ensures done
{
  var tmp: int := vals[p];
  vals[p] := vals[q];
  vals[q] := tmp;
  done := true;
}
