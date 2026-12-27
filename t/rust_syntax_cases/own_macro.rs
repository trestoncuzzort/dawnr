// Case file of t/test_lift_rust.py: a file that defines its own `vec!`. The grammar helper reads `vec!` as the
// standard one, so the reader must refuse every function of such a file.

macro_rules! vec {
    ($($x:expr),*) => {
        [$($x),*].len()
    };
}

pub fn uses_own(a: usize) -> usize {
    vec![a, a]
}

pub fn uses_none(a: usize) -> usize {
    a
}
