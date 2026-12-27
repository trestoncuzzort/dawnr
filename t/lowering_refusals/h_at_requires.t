t 1
task h_at_requires(s: seq, x: int, z: int) returns (r: int)
  requires (if x * x + z * z == 1000006000010 then s[x + 41] else 0) == (if x * x + z * z == 1000006000010 then s[x + 41] else 0)
  ensures r == 0
{
  r := 0;
}
