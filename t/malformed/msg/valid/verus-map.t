datatype D = C(v: int)
t 1 task f(m: map<int, D>) returns (r: int) requires forall k in [0, 3) . k in m and m[k].v == 1 ensures r == 1 { r := 1; }
