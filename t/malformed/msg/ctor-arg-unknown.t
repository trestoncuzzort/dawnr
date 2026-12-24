datatype D = C(v: int)
t 1 task f(x: int) returns (r: int) ensures true { var d: D := D.C(g(x)); r := 1; }
