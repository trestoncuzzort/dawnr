t 1
task f(v: table, p: ref) returns (r: int)
  ensures true
{
  v[p] := 1;
  r := 0;
}
