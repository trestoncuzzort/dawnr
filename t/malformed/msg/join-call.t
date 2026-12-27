t 1 task f(rows: seq<seq>, sep: seq) returns (r: seq) ensures true { r := join(rows, sep); }
