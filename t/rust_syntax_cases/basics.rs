// Case file of t/test_lift_rust.py: what the first rules of the plain Rust reader read.

pub fn add(a: i64, b: i64) -> i64 {
    a + b
}

pub fn unsigned(n: u32) -> u64 {
    let t: u64 = 7;
    if n > 0 {
        return t;
    }
    t
}

pub fn early(a: i32, b: i32) -> i32 {
    if a > b {
        return a - b;
    }
    b - a
}

pub fn count_up(n: u64) -> u64 {
    let mut total = 0;
    let mut i = 0;
    while i < n {
        total += i;
        i += 1;
    }
    total
}

pub fn for_range(n: usize) -> usize {
    let mut total = 0;
    for i in 0..n {
        total += i;
    }
    total
}

pub fn for_inclusive(n: u32) -> u32 {
    let mut total = 0;
    for i in 1..=n {
        total += i;
    }
    total
}

pub fn for_end_changes(n: usize) -> Vec<usize> {
    let mut v = vec![n];
    for i in 0..v.len() {
        v.push(i);
    }
    v
}

pub fn push_and_set(x: i32, y: i32) -> Vec<i32> {
    let mut v = vec![x, x];
    v.push(x);
    v[0] = y;
    v[1] += 2;
    v
}

pub fn tail_if(a: i32, b: i32) -> i32 {
    if a < b {
        a
    } else {
        b
    }
}

pub fn if_value(a: i32, b: i32) -> i32 {
    let m = if a < b { a } else { b };
    m + 1
}

pub fn else_if(a: i32) -> i32 {
    if a < 0 {
        -1
    } else if a == 0 {
        0
    } else {
        1
    }
}

pub fn pair(a: i32, b: i32) -> (i32, i32) {
    (b, a)
}

pub fn pair_by_return(a: i32, b: bool) -> (bool, i32) {
    if b {
        return (false, a);
    }
    (true, a + 1)
}

pub fn vec_literal(a: i64) -> Vec<i64> {
    let e: Vec<i64> = vec![];
    let mut w = vec![a, a + 1];
    w.push(e.len() as i64);
    w
}

pub fn slices(v: &[i32], a: usize, b: usize) -> Vec<i32> {
    let mut out = v[a..b].to_vec();
    let tail = &v[a..];
    let head = &v[..b];
    let all = &v[..];
    out.push(tail[0] + head[0] + all[0]);
    out
}

pub fn inclusive_slice(v: &[i32], a: usize, b: usize) -> Vec<i32> {
    v[a..=b].to_vec()
}

pub fn unsigned_elements(v: &[u32]) -> u32 {
    let mut m = 0;
    for i in 0..v.len() {
        if v[i] > m {
            m = v[i];
        }
    }
    m
}

pub fn mut_param(mut a: u64, b: u64) -> u64 {
    a += b;
    a
}

pub fn logic(a: bool, b: bool, c: bool) -> bool {
    a && !b || c
}

pub fn guarded_index(v: &[i32], i: usize) -> bool {
    i < v.len() && v[i] == 0
}

pub fn refs(v: &Vec<i32>, i: usize) -> i32 {
    let w = &v;
    *&w[i]
}

pub fn only_lifetimes<'a>(v: &'a [i32]) -> usize {
    v.len()
}

pub fn pop_statement(mut v: Vec<i32>) -> Vec<i32> {
    v.pop();
    v
}

pub fn block_value(a: i32) -> i32 {
    let b = {
        let c = a + 1;
        c * 2
    };
    b - a
}

pub fn nested_block(a: i32) -> i32 {
    let mut x = a;
    {
        x += 1;
    }
    x
}

pub fn later_assigned(a: i32) -> i32 {
    let x;
    if a > 0 {
        x = 1;
    } else {
        x = 2;
    }
    x
}

pub fn returns_only(n: u32) -> u32 {
    let mut i = 0;
    while i < n {
        if i == 7 {
            return i;
        }
        i += 1;
    }
    return i;
}

pub fn flag_loop(n: u32) -> u32 {
    let mut done = false;
    let mut i = 0;
    while !done {
        i += 1;
        if i >= n {
            done = true;
        }
    }
    i
}

pub const fn constant_function(a: u8) -> u8 {
    a
}

/// A doc comment, and attributes that do not change what a function computes.
#[inline]
#[must_use]
#[allow(clippy::needless_return)]
pub fn documented(a: i32) -> i32 {
    return a;
}

pub fn limits(a: i64) -> bool {
    a < i64::MAX && a > i64::MIN && a != u8::MAX as i64 && a < isize::MAX as i64
}

pub fn byte_literal() -> u8 {
    b'a'
}

pub fn literals(a: u64) -> u64 {
    a + 1_000 + 0xff + 0b11 + 0o17 + 7u64
}

pub fn unit_if(mut a: i32, c: bool) -> i32 {
    if c {
        a += 1
    }
    a
}

pub fn equal_vectors(a: &[i32], b: &[i32]) -> bool {
    a == b
}

pub fn nested_vectors(g: &Vec<Vec<i64>>, i: usize, j: usize) -> i64 {
    g[i][j] + g[i].len() as i64
}

pub fn shadowed_loop_variable(n: usize) -> usize {
    let i = 100;
    let mut s = 0;
    for i in 0..n {
        s += i;
    }
    s + i
}

pub fn first_repeat(v: &[i32]) -> usize {
    for i in 0..v.len() {
        let mut j = i + 1;
        while j < v.len() {
            if v[i] == v[j] {
                return j;
            }
            j += 1;
        }
    }
    v.len()
}
