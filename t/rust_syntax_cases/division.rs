// Case file of t/test_lift_rust.py: Rust's `/` and `%` truncate toward zero, t's are Euclidean.

pub fn unsigned_div(a: u32, b: u32) -> u32 {
    a / b + a % b
}

pub fn signed_by_literal(a: i32) -> i32 {
    a / 3 + a % 3
}

pub fn signed_by_variable(a: i32, b: i32) -> i32 {
    a / b
}

pub fn signed_by_negative_literal(a: i32) -> i32 {
    a / -3
}

pub fn euclid(a: i64, b: i64) -> i64 {
    a.div_euclid(b) + a.rem_euclid(b)
}

pub fn untyped_local() -> i32 {
    let k = 10;
    k / 2
}

pub fn div_assign(x: u64) -> u64 {
    let mut y = x;
    y /= 2;
    y %= 7;
    y
}

pub fn element_div(v: &[u32], i: usize) -> u32 {
    v[i] / 2
}

pub fn widened_then_divided(x: u32, k: i64) -> i64 {
    (x as i64 + k) / 2
}

pub fn widened_untyped_then_divided(x: u32) -> i64 {
    let k = -3;
    (x as i64 + k) / 2
}

pub fn widened_by_variable(x: u32, k: i64) -> i64 {
    (x as i64 + k) / (x as i64)
}

pub fn length_div(v: &[i32], k: usize) -> usize {
    v.len() / k
}

// The type found for a local with no written type goes with it: an unsigned one divides as it is.
pub fn unsigned_through_a_local(c: bool, a: u32, b: u32, k: u32) -> u32 {
    let m = if c { a } else { b };
    m / k
}

pub fn signed_through_a_local(c: bool, a: i32, b: i32, k: i32) -> i32 {
    let m = if c { a } else { b };
    m / k
}
