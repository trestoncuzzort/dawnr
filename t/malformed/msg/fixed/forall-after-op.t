t 1 task f(x: int) returns (r: bool) ensures r == (x > 0 and (forall i in [0, x) . i >= 0)) { r := true; }
