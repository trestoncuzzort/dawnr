t 1
task partial_loop(n: int) returns (r: int)
  requires n >= 0
  ensures r == 0
{
  for i in [0, n) {
    r := 0;
  }
}
