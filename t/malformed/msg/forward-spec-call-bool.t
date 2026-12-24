t 1 task f(x: int) returns (r: bool) ensures r == (rv(x) == 2)
spec fun a(n: int): bool = rv(n) == 2
spec fun rv(n: int): int = n
{ r := true; }
