t 1
task method_early_return_loop(n: int) returns (r: int)
  requires n >= 0
  ensures r == 0
method m(k: int) returns (q: int)
  requires k >= 0
  ensures q == 0
{
  var i: int := k;
  while i > 0
    invariant i >= 0
    decreases i
  {
    return 0;
  }
}
{
  r := m(n);
}
