// Case file of t/test_lift_rust.py: integer literals. The compile that answers for a function caps lints at
// allow, and under that flag a literal that does not fit the type it takes compiles and wraps (300 as a u8 is
// 44). The reader must show that every literal fits its type, or refuse.

pub fn fits_declared() -> u8 {
    let x: u8 = 200;
    x
}

pub fn wraps_declared() -> u8 {
    let x: u8 = 300;
    x
}

pub fn wraps_compared(a: u8) -> bool {
    a == 300
}

pub fn wraps_returned() -> u8 {
    300
}

pub fn wraps_by_return(a: bool) -> i8 {
    if a {
        return 200;
    }
    1
}

pub fn fits_other_side(a: u64) -> u64 {
    a + 4_000_000_000
}

pub fn wraps_other_side(a: u32) -> u32 {
    a + 5_000_000_000
}

pub fn literal_on_the_left(a: i8) -> bool {
    200 > a
}

pub fn small_untyped(a: u8) -> u8 {
    let k = 100;
    a + k
}

pub fn big_untyped(a: u8) -> u8 {
    let k = 200;
    a + k
}

pub fn big_untyped_wraps(a: i8) -> i8 {
    let k = 200;
    a + k
}

pub fn suffix_fits() -> u8 {
    200u8
}

pub fn suffix_wraps() -> u8 {
    300u8
}

pub fn least_i8() -> i8 {
    -128
}

pub fn least_i8_suffix() -> i8 {
    -128i8
}

pub fn below_i8() -> i8 {
    -129
}

pub fn negative_untyped(a: i64) -> i64 {
    let k = -128;
    a + k
}

pub fn negative_untyped_big(a: i64) -> i64 {
    let k = -129;
    a + k
}

pub fn pushed(mut v: Vec<u8>) -> Vec<u8> {
    v.push(300);
    v
}

pub fn stored(mut v: Vec<u8>) -> Vec<u8> {
    v[0] = 300;
    v
}

pub fn vector_of_literals() -> Vec<u8> {
    vec![1, 300]
}

pub fn vector_untyped() -> Vec<u8> {
    let v = vec![1, 200];
    v
}

pub fn index_literal(v: &[i32]) -> i32 {
    v[300]
}

pub fn method_argument(a: i8) -> i8 {
    a.min(200)
}

pub fn range_typed(n: u8) -> u32 {
    let mut s = 0;
    for _i in 0..n {
        s += 1;
    }
    s
}

pub fn range_wraps(n: u8) -> u32 {
    let mut s = 0;
    for _i in 300..n {
        s += 1;
    }
    s
}

pub fn range_untyped() -> u32 {
    let mut s = 0;
    for _i in 0..1000 {
        s += 1;
    }
    s
}

pub fn range_small_untyped() -> u32 {
    let mut s = 0;
    for _i in 0..10 {
        s += 1;
    }
    s
}

pub fn spelled(a: i64) -> i64 {
    a + 1_000_i64 + 0x_ff + 0b1111_0000 + 0o7_7
}

pub fn hex_that_ends_like_a_float(a: u32) -> u32 {
    a + 0x1f32
}

pub fn hex_wraps() -> u8 {
    let x: u8 = 0x1ff;
    x
}

pub fn in_a_branch(a: u8, c: bool) -> u8 {
    a + if c { 300 } else { 1 }
}

pub fn assigned(a: u8) -> u8 {
    let mut x = a;
    x = 300;
    x
}

pub fn compared_with_length(v: &[i32]) -> bool {
    v.len() > 5_000_000_000
}
