t 1 task f(x: int) returns (r: int) ensures r == a(x)
spec fun a(n: int): int = if n <= 0 then 0 else a(n - 1) + 1
{ r := x; }
