t 1
task f(n: int, p: ref) returns (r: int)
  ensures unchanged n except p
{
  r := 0;
}
