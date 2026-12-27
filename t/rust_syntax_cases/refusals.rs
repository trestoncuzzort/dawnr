// Case file of t/test_lift_rust.py: one function for each thing the first rules refuse by name.
#![allow(unused)]
use std::collections::{BTreeMap, HashMap, HashSet};

pub struct Point {
    pub x: i32,
    pub y: i32,
}

const LIMIT: i32 = 10;

pub fn uses_macro(a: i32) -> i32 {
    println!("{}", a);
    a
}

pub fn macro_value(a: i32) -> bool {
    matches!(a, 1 | 2)
}

pub fn vec_repeat(n: usize) -> Vec<i32> {
    vec![0; n]
}

pub fn asserts(a: i32) -> i32 {
    assert!(a > 0);
    a
}

pub fn asserts_equal(a: i32) -> i32 {
    assert_eq!(a, 1, "not one");
    debug_assert!(a > 0);
    a
}

pub fn panics(a: i32) -> i32 {
    if a < 0 {
        panic!("negative");
    }
    a
}

pub fn unreachable_(a: i32) -> i32 {
    if a > 0 {
        return a;
    }
    unreachable!()
}

pub fn todo_(a: i32) -> i32 {
    todo!()
}

pub fn loops(n: u32) -> u32 {
    let mut i = 0;
    loop {
        if i >= n {
            return i;
        }
        i += 1;
    }
}

pub fn breaks(n: u32) -> u32 {
    let mut i = 0;
    while i < n {
        if i == 3 {
            break;
        }
        i += 1;
    }
    i
}

pub fn continues(n: u32) -> u32 {
    let mut s = 0;
    for i in 0..n {
        if i == 3 {
            continue;
        }
        s += i;
    }
    s
}

pub fn matches_(a: i32) -> i32 {
    match a {
        0 => 1,
        _ => a,
    }
}

pub fn if_let(a: i32) -> i32 {
    if let 0 = a {
        1
    } else {
        a
    }
}

pub fn while_let(a: i32) -> i32 {
    let mut x = a;
    while let 1..=9 = x {
        x += 10;
    }
    x
}

pub fn let_else(a: i32) -> i32 {
    let 0 = a else {
        return 1;
    };
    0
}

pub fn closure(a: i32) -> i32 {
    let f = |x: i32| x + 1;
    f(a)
}

pub fn tuple_pattern(a: i32, b: i32) -> i32 {
    let (x, y) = (a, b);
    x + y
}

pub fn wild_let(a: i32) -> i32 {
    let _ = a + 1;
    a
}

pub fn for_pattern(v: &[i32]) -> i32 {
    let mut s = 0;
    for (i, x) in v.iter().enumerate() {
        s += x + i as i32;
    }
    s
}

pub fn mut_loop_variable(n: u32) -> u32 {
    let mut s = 0;
    for mut i in 0..n {
        i += 1;
        s += i;
    }
    s
}

pub fn mut_reference(a: i32) -> i32 {
    let mut x = a;
    let r = &mut x;
    *r += 1;
    x
}

pub fn ref_pattern(a: i32) -> i32 {
    let ref r = a;
    *r
}

pub fn label(n: u32) -> u32 {
    let mut i = 0;
    'outer: while i < n {
        i += 1;
    }
    i
}

pub fn unsafe_(a: i32) -> i32 {
    unsafe { a }
}

pub fn nested_item(a: i32) -> i32 {
    fn inner(x: i32) -> i32 {
        x
    }
    inner(a)
}

pub fn struct_literal(a: i32) -> i32 {
    let p = Point { x: a, y: a };
    p.x
}

pub fn tries(a: i32) -> Option<i32> {
    let b = a.checked_add(1)?;
    Some(b)
}

pub fn string_param(s: &str) -> usize {
    s.len()
}

pub fn string_literal() -> usize {
    let s = "abc";
    s.len()
}

pub fn char_param(c: char) -> bool {
    c == 'a'
}

pub fn char_literal(a: u32) -> bool {
    a == 'a' as u32
}

pub fn float_param(x: f64) -> f64 {
    x
}

pub fn float_literal(a: i32) -> bool {
    let x = 1.5;
    x > 1.0 && a > 0
}

pub fn array_param(a: [i32; 4]) -> i32 {
    a[0]
}

pub fn array_literal(i: usize) -> i32 {
    let a = [1, 2, 3];
    a[i]
}

pub fn array_repeat(i: usize) -> i32 {
    let a = [0; 4];
    a[i]
}

pub fn bit_and(a: u32, b: u32) -> u32 {
    a & b
}

pub fn shift(a: u32) -> u32 {
    a << 2
}

pub fn xor_assign(a: u32, b: u32) -> u32 {
    let mut x = a;
    x ^= b;
    x
}

pub fn bit_not(a: i32) -> i32 {
    !a
}

pub fn bool_and_without_short_circuit(a: bool, b: bool) -> bool {
    a & b
}

pub fn constant(a: i32) -> i32 {
    a + LIMIT
}

pub fn bits_constant() -> u32 {
    u32::BITS
}

pub fn stmt_attribute(a: i32) -> i32 {
    #[allow(unused)]
    let z = 3;
    a
}

#[cfg(not(test))]
pub fn fn_attribute(a: i32) -> i32 {
    a
}

pub fn generic<T: Copy>(a: T) -> T {
    a
}

pub fn const_generic<const N: usize>(a: usize) -> usize {
    a + N
}

pub fn impl_trait(v: impl Iterator<Item = i32>) -> i32 {
    v.sum()
}

pub fn mut_ref_param(v: &mut Vec<i32>) {
    v.push(1);
}

pub fn mut_ref_param_with_result(v: &mut Vec<i32>) -> usize {
    v.push(1);
    v.len()
}

pub fn option_result(a: i32) -> Option<i32> {
    if a > 0 {
        Some(a)
    } else {
        None
    }
}

pub fn struct_param(p: Point) -> i32 {
    p.x
}

pub fn tuple_param(p: (i32, i32)) -> i32 {
    p.0
}

pub fn triple(a: i32) -> (i32, i32, i32) {
    (a, a, a)
}

pub fn pair_of_vectors(a: Vec<i32>) -> (Vec<i32>, i32) {
    (a, 1)
}

pub fn tuple_value(a: i32) -> i32 {
    let p = (a, a);
    p.0
}

pub fn map_param(m: &HashMap<i32, i32>) -> usize {
    m.len()
}

pub fn tree_map_param(m: &BTreeMap<i32, i32>) -> usize {
    m.len()
}

pub fn set_param(s: &HashSet<i32>) -> usize {
    s.len()
}

pub fn nothing(a: i32) {
    let _b = a;
}

pub fn deep(v: &Vec<Vec<Vec<i32>>>) -> usize {
    v.len()
}

pub fn bools(v: &[bool]) -> usize {
    v.len()
}

pub fn range_value(n: usize) -> usize {
    let r = 0..n;
    r.len()
}

pub fn compare_vectors(a: &Vec<i32>, b: &Vec<i32>) -> bool {
    a < b
}

pub fn compare_bools(a: bool, b: bool) -> bool {
    a < b
}

pub fn expression_statement(a: i32) -> i32 {
    a + 1;
    a
}

pub fn nested_index_assign(mut g: Vec<Vec<i32>>) -> Vec<Vec<i32>> {
    g[0][0] = 1;
    g
}

pub fn raw_identifier(r#type: i32) -> i32 {
    r#type
}

pub fn assignment_in_a_value(a: i32) -> i32 {
    let mut x = a;
    let y = {
        x += 1;
        x
    };
    y
}

pub fn if_without_else_value(a: i32) -> i32 {
    let mut x = a;
    let _u = if a > 0 { x += 1 };
    x
}

pub fn several(a: i32) -> i32 {
    println!("{}", a);
    let mut x = a;
    loop {
        x += 1;
        if x > 3 {
            return x as u8 as i32;
        }
    }
}

pub fn only_a_macro(a: i32) -> i32 {
    dbg!(a);
    a + 1
}

pub async fn asynchronous(a: i32) -> i32 {
    a
}

pub unsafe fn unsafe_function(a: i32) -> i32 {
    a
}

pub extern "C" fn foreign(a: i32) -> i32 {
    a
}

pub fn where_clause<'a, 'b>(v: &'a [i32], w: &'b [i32]) -> usize
where
    'a: 'b,
{
    v.len() + w.len()
}

pub fn boxed(a: Box<i32>) -> i32 {
    *a
}

pub fn never(a: i32) -> ! {
    std::process::exit(a)
}

pub fn pointer(a: *const i32) -> usize {
    a as usize
}

pub fn turbofish(a: i32) -> i64 {
    i64::from(a)
}

pub fn method_turbofish(v: &[i32]) -> Vec<i32> {
    v.iter().copied().collect::<Vec<i32>>()
}

pub fn dereferenced_assignment(mut v: Vec<i32>) -> Vec<i32> {
    let w = &mut v;
    w[0] = 1;
    v
}

// One refusal each: what follows from the first thing refused is not a refusal of its own.
pub type Count = u32;

pub fn number_for_a_refused_type() -> u32 {
    let n: Count = 300;
    n
}

pub fn number_after_a_refused_value(s: &str) -> bool {
    s.len() > 300
}

pub fn number_before_a_refused_value(s: &str) -> bool {
    300 < s.len()
}

pub fn number_with_no_type() -> bool {
    let x = 7;
    300 < x
}

pub fn returns_early(a: i32) {
    if a > 0 {
        return;
    }
    let _b = a;
}

pub fn open_range(n: u32) -> u32 {
    let mut s = 0;
    for i in 0.. {
        if i >= n {
            return s;
        }
        s += i;
    }
    s
}

pub fn reversed_range(n: u32) -> u32 {
    let mut s = 0;
    for i in (0..n).rev() {
        s += i;
    }
    s
}

pub fn float_written_as_an_integer(a: i32) -> bool {
    let x = 1f32;
    x > 0.5 && a > 0
}

pub fn pushes_a_vector_of_vectors(g: Vec<Vec<i32>>) -> usize {
    let mut all = Vec::new();
    all.push(g);
    all.len()
}
