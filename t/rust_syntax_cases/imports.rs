// Case file of t/test_lift_rust.py: a file that imports names from a module of its own. A star import can bring
// in a function, a type or a trait under any name, and the reader does not look inside the module.

mod inner {
    pub fn max(a: i32, _b: i32) -> i32 {
        a
    }
}

use inner::*;

pub fn star_max(a: i32, b: i32) -> i32 {
    max(a, b)
}

pub fn bystander(a: i32) -> i32 {
    a + 1
}
