// Case file of t/test_lift_rust.py: a file with a trait of its own whose method is named like a standard one.
// Method lookup tries the receiver by value before it tries a reference to it, so `v.len()` on an owned vector is
// the trait's method here, and it answers 7.

pub trait Len {
    fn len(self) -> usize;
}

impl Len for Vec<i32> {
    fn len(self) -> usize {
        7
    }
}

pub fn takes_the_trait(v: Vec<i32>) -> usize {
    v.len()
}

pub fn another_method(v: Vec<i32>) -> Vec<i32> {
    v.clone()
}

pub fn no_method(a: i64) -> i64 {
    a + 1
}
