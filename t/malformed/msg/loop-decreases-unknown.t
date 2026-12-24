t 1 task f(x: int) returns (r: int) ensures true { var i: int := 0; while i < x invariant i >= 0 decreases g(x) { i := i + 1; } r := i; }
