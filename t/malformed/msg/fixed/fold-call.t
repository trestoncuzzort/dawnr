t 1 task f(s: seq) returns (r: int) ensures r == fold((a, x) => a + x, 0, s) { r := 0; }
