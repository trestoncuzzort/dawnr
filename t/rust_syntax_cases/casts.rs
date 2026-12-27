// Case file of t/test_lift_rust.py: `as` between integer types. A cast never panics, so one that can lose a
// value must be refused: running the function would not show it.

pub fn widen(x: u32) -> u64 {
    x as u64
}

pub fn signed_widen(x: i8) -> i64 {
    x as i64
}

pub fn unsigned_to_wider_signed(x: u16) -> i32 {
    x as i32
}

pub fn literal_suffix() -> u64 {
    7u8 as u64
}

pub fn literal_cast() -> u64 {
    7 as u64
}

pub fn negative_literal_cast() -> i64 {
    -1 as i64
}

pub fn literal_cast_wraps() -> u8 {
    300 as u8
}

pub fn literal_cast_big() -> u64 {
    3_000_000_000 as u64
}

pub fn narrow(x: u64) -> u32 {
    x as u32
}

pub fn signed_to_unsigned(x: i32) -> u32 {
    x as u32
}

pub fn signed_to_wider_unsigned(x: i8) -> u64 {
    x as u64
}

pub fn same_width_sign_change(x: u32) -> i32 {
    x as i32
}

pub fn sum_narrowed(a: u32, b: u32) -> u8 {
    (a + b) as u8
}

pub fn unknown_source() -> u8 {
    let k = 0;
    k as u8
}

pub fn bool_as_int(b: bool) -> i32 {
    b as i32
}

pub fn to_float(x: i32) -> i32 {
    (x as f64) as i32
}

pub fn index_cast(v: &[i64], i: i64) -> i64 {
    v[i as usize]
}

pub fn index_cast_small(v: &[i64], i: i8) -> i64 {
    v[i as usize]
}

pub fn index_cast_i128(v: &[i64], i: i128) -> i64 {
    v[i as usize]
}

pub fn index_cast_u128(v: &[i64], i: u128) -> i64 {
    v[i as usize]
}

pub fn index_cast_not_direct(v: &[i64], i: i32) -> i64 {
    let k = i as usize;
    v[k]
}

pub fn index_cast_in_a_sum(v: &[i64], i: i32) -> i64 {
    v[i as usize + 1]
}

pub fn index_cast_to_u32(v: &[i64], i: i64) -> i64 {
    v[i as u32 as usize]
}

pub fn range_cast(v: &[i64], a: i64, b: i64) -> Vec<i64> {
    v[a as usize..b as usize].to_vec()
}

// `..=E` ends one past E: read as E itself, `b as usize` with b = -1 would end the slice at 0, where Rust panics.
pub fn inclusive_range_cast(v: &[i64], a: i64, b: i64) -> Vec<i64> {
    v[a as usize..=b as usize].to_vec()
}

pub fn inclusive_range_cast_unsigned(v: &[i64], a: i64, b: u32) -> Vec<i64> {
    v[a as usize..=b as usize].to_vec()
}

pub fn assigned_index_cast(mut v: Vec<i64>, i: i64) -> Vec<i64> {
    v[i as usize] = 0;
    v
}

pub fn len_cast(v: &[i64]) -> i64 {
    v.len() as i64
}

pub fn len_cast_narrow(v: &[i64]) -> i32 {
    v.len() as i32
}

pub fn usize_to_u64(n: usize) -> u64 {
    n as u64
}

pub fn u64_to_usize(n: u64) -> usize {
    n as usize
}

pub fn same_type(n: i32) -> i32 {
    n as i32
}

pub fn element_widen(v: &[u8], i: usize) -> u32 {
    v[i] as u32
}

pub fn difference_widen(a: u8, b: u8) -> i32 {
    (a - b) as i32
}
