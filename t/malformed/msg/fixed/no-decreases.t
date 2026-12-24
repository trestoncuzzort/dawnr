t 1 task f(x: int) returns (r: int) ensures r == 0 { r := x; var i: int := 0; while i < x invariant i >= 0 invariant i <= x decreases x - i { i := i + 1; } }
