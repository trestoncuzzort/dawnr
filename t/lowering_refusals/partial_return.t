t 1
task partial(x: int) returns (r: int)
  ensures r == 0
{
  if x > 0 {
    r := 0;
  }
}
