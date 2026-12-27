// Case file of t/test_lift_rust.py: `min` and `max` as functions. A bare name is the standard one only when the
// file imports it from the standard library under that name.
use std::cmp;
use std::cmp::min as smallest_of;
use std::cmp::{max, min};
use std::vec::Vec;

pub fn imported_min(a: i32, b: i32) -> i32 {
    min(a, b)
}

pub fn imported_max(a: u8, b: u8) -> u8 {
    max(a, b)
}

pub fn module_min(a: i32, b: i32) -> i32 {
    cmp::min(a, b)
}

pub fn core_max(a: i64, b: i64) -> i64 {
    core::cmp::max(a, b)
}

pub fn renamed(a: i32, b: i32) -> i32 {
    smallest_of(a, b)
}

pub fn imported_vec(a: i32) -> Vec<i32> {
    let mut v = Vec::new();
    v.push(a);
    v
}
