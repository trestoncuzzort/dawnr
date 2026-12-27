t 1
task f(v: table, p: ref) returns (r: int)
  ensures true
method m(u: table, a: ref) returns (z: int)
  ensures true
{
  u[a] := 1;
  z := 0;
}
{
  r := 0;
}
