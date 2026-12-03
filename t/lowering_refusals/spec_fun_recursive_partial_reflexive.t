t 1
gate recursion
task spec_fun_recursive_partial_reflexive(s: seq, n: int) returns (r: int)
  requires n >= 0
  ensures first_after(s, n) == first_after(s, n)
  ensures r == 0
spec fun first_after(a: seq, k: int): int
  decreases k
= if k <= 0 then a[0] else first_after(a, k - 1)
{
  r := 0;
}
