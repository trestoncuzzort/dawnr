t 1 task f(x: int) returns (r: int) ensures true { r := if x > 0 then g(x) else 1; }
