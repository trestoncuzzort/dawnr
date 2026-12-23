t 1
task f(v: table, n: int) returns (r: int)
  modifies v
  ensures true
  decreases n
{
  if n == 0 {
    r := 0;
  } else {
    r := f(v, n - 1);
  }
}
