t 1 task f(s: seq, x: int) returns (r: bool) ensures r == (s.count([x]) == 0) { r := true; }
