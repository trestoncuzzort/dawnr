t 1 task f(x: int) returns (r: int) ensures true
spec fun h(n: int): int = n
{ r := h(g(x)); }
