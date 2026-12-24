t 1 task f(x: int) returns (r: int) ensures r == c(x)
spec fun c(n: int): int = d(n)
spec fun d(n: int): int = c(n)
{ r := x; }
