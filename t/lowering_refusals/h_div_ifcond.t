t 1
task h_div_ifcond(s: seq, x: int, z: int) returns (r: int)
  ensures r == 0
{
  if (if x * x + z * z == 1000006000010 then 7 / (z - 1) else 0) == 0 {
    r := 0;
  } else {
    r := 0;
  }
}
