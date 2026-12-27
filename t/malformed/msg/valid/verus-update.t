datatype D = C(v: int)
t 1 task f(m: map<int, D>, d: D) returns (r: int) ensures forall k in [0, 3) . m[k := d][k].v == d.v ensures r == 1 { r := 1; }
