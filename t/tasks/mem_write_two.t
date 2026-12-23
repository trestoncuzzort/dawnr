t 1
task mem_write_two(vals: table, p: ref, q: ref) returns (done: bool)
  modifies vals
  requires p != null
  requires q != null
  ensures vals[q] == 2
  ensures p != q ==> vals[p] == 1
  ensures unchanged vals except p, q
  ensures done
{
  vals[p] := 1;
  vals[q] := 2;
  done := true;
}
