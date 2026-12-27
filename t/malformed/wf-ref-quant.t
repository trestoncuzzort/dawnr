t 1
task f(s: seq<ref>) returns (r: int)
  ensures forall x in s . x != null
{
  r := 0;
}
