// Case file of t/test_lift_rust.py: a file that gives its own meaning to a name the reader relies on. Here `u8`
// is a 64-bit signed integer, so `a + 1000` has an answer where a real u8 would have none.
#![allow(non_camel_case_types)]

type u8 = i64;

pub fn own_u8(a: u8) -> u8 {
    a + 1000
}

pub fn bystander(a: i32) -> i32 {
    a + 1
}
