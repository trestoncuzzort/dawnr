t 1 task f(x: int) returns (r: int) ensures r == a(x)
spec fun rv(n: int): int = n
spec fun a(n: int): int = rv(n) + 1
{ r := x; }
