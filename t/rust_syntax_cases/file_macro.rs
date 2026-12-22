// Case file of t/test_lift_rust.py: a file that calls a macro where an item stands. Such a macro can define a
// function, a type or a trait under any name, and the grammar helper does not open it.

macro_rules! make {
    ($name:ident) => {
        pub fn $name(a: i32) -> i32 {
            a
        }
    };
}

make!(made);

pub fn plain(a: i32) -> i32 {
    a + 1
}
