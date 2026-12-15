// Case file of t/test_lift_rust.py: a star import, here from the standard library. It brings in every public
// name of the module, and the reader keeps no list of them.
#![allow(unused_imports)]

use std::collections::*;

pub fn plain(a: i32) -> i32 {
    a + 1
}
