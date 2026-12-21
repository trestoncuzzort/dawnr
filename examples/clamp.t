t 1
task clamp(x: int, lo: int, hi: int) returns (r: int)
  requires lo <= hi
  ensures lo <= r and r <= hi
  ensures lo <= x and x <= hi ==> r == x
  ensures x < lo ==> r == lo
  ensures x > hi ==> r == hi
{
  if x < lo {
    r := lo;
  } else {
    if x > hi {
      r := hi;
    } else {
      r := x;
    }
  }
}
