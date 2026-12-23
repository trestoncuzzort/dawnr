t 1
task f(v: table) returns (r: int)
  ensures true
{
  r := len([v]);
}
