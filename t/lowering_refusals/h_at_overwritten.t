t 1
task h_at_overwritten(s: seq, x: int, z: int) returns (r: int)
  ensures r == 0
{
  r := (if x * x + z * z == 1000006000010 then s[x + 41] else 0);
  r := 0;
}
