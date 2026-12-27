t 1
task u17b(a: array, n: int) returns (r: int)
  modifies a
  requires len(a) > 0
  ensures n <= 0 ==> r == 0
{
  a[0] := 1;
  if n > 0 {
    r := 7;
  }
}
