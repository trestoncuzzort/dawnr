t 1 task f(x: int) returns (r: bool) ensures r == (forall k in [0, g(x)) . k >= 0) { r := true; }
