t 1
task a02(s: seq) returns (r: int)
  ensures r == 0
{
  var i: int := 0;
  while i < len(s)
    invariant 0 <= i and i <= len(s)
    invariant r == 0
    decreases len(s) - i
  {
    if s[i] == 7 {
      return 0;
    }
    i := i + 1;
  }
}
