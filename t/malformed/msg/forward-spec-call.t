t 1 task f(x: int) returns (r: int) ensures r == a(x)
spec fun a(n: int): int = rv(n) + 1
spec fun rv(n: int): int = n
{ r := x; }
