// Case file of t/test_lift_rust.py: the type spellings the first rules read.

pub fn all_integers(a: i8, b: i16, c: i32, d: i64, e: i128, f: isize, g: u8, h: u16, i: u32, j: u64, k: u128,
                    l: usize) -> bool {
    a == 0 && b == 0 && c == 0 && d == 0 && e == 0 && f == 0 && g == 0 && h == 0 && i == 0 && j == 0 && k == 0
        && l == 0
}

pub fn boolean(a: bool) -> bool {
    !a
}

pub fn full_path(v: std::vec::Vec<u8>) -> usize {
    v.len()
}

pub fn returns_a_reference(v: &[i32]) -> &[i32] {
    &v[1..]
}

pub fn reference_to_integer(a: &i32, b: &bool) -> i32 {
    if *b {
        *a
    } else {
        *a + 1
    }
}

pub fn bool_pair(a: i32) -> (bool, i32) {
    (a > 0, a)
}

#[allow(unused_parens)]
pub fn paren_type(a: (i32)) -> (i32) {
    a
}

pub fn nested(v: &Vec<Vec<i64>>) -> usize {
    v.len()
}

pub fn slice_of_vectors(v: &[Vec<u8>]) -> usize {
    v.len()
}

pub fn unsigned_result(v: Vec<u16>) -> Vec<u16> {
    v
}
