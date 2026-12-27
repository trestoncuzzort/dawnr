t 1
task spec_fun_partial_reflexive(s: seq) returns (r: int)
  ensures head(s) == head(s)
  ensures r == 0
spec fun head(a: seq): int = a[0]
{
  r := 0;
}
