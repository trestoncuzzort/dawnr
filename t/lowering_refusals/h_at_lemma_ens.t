t 1
task h_at_lemma_ens(s: seq, x: int, z: int) returns (r: int)
  ensures r == 0
lemma lm(s: seq, x: int, z: int)
  ensures (if x * x + z * z == 1000006000010 then s[x + 41] else 0) == (if x * x + z * z == 1000006000010 then s[x + 41] else 0)
{
}
{
  lm(s, x, z);
  r := 0;
}
