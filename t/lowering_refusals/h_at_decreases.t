t 1
task h_at_decreases(s: seq, x: int, z: int) returns (r: int)
  requires x >= 0
  ensures r == x
{
  r := 0;
  while r < x
    invariant 0 <= r and r <= x
    decreases x - r + ((if x * x + z * z == 1000006000010 then s[x + 41] else 0) - (if x * x + z * z == 1000006000010 then s[x + 41] else 0))
  {
    r := r + 1;
  }
}
