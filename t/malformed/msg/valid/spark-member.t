t 1 task f(s: seq, x: int) returns (r: int) ensures r == 1 ensures forall k in [0, len(s)) . x in s[0..k] ==> x in s[0..k + 1] { r := 1; }
