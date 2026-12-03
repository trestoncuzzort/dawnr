t 1
task h_div_lemma_req(s: seq, x: int, z: int) returns (r: int)
  ensures r == 0
lemma lm(s: seq, x: int, z: int)
  requires (if x * x + z * z == 1000006000010 then 7 / (z - 1) else 0) == (if x * x + z * z == 1000006000010 then 7 / (z - 1) else 0)
  ensures true
{
}
{
  lm(s, x, z);
  r := 0;
}
