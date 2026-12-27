// Case file of t/test_lift_rust.py: an import that gives a name the reader relies on to something else. `Vec` is
// a double-ended queue here.

use std::collections::VecDeque as Vec;

pub fn length(v: Vec<i32>) -> usize {
    v.len()
}

pub fn bystander(a: i32) -> i32 {
    a + 1
}
