t 1 task f(s: seq) returns (r: int) ensures r == s.fold((a, x) => a + x, 0) { r := 0; }
