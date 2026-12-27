t 1 task f(x: int) returns (r: int) ensures true { if x > 0 { r := 1; } else { if x < 0 { r := 2; } else { r := 0; } } }
