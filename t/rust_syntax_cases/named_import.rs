// Case file of t/test_lift_rust.py: a file that imports one name from a module of its own. The name is a trait
// here, and a trait in scope can give a method such as `len` another meaning (see own_trait.rs). The reader does
// not look inside the module, so it cannot tell a trait from anything else.

mod inner {
    pub trait Len {
        fn len(self) -> usize;
    }

    impl Len for Vec<i32> {
        fn len(self) -> usize {
            7
        }
    }
}

use inner::Len;

pub fn takes_the_trait(v: Vec<i32>) -> usize {
    v.len()
}

pub fn bystander(a: i32) -> i32 {
    a + 1
}
