t 1 task f(x: int) returns (r: int) ensures r == x
lemma elif(a: int) ensures true { }
{ r := x; elif(x); }
