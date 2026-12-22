// Case file of t/test_lift_rust.py: methods and calls. Only a short list is read, each with the meaning it has
// in plain Rust; a name the Verus reader knows with another meaning must be refused here.
use std::ops::Add;

fn min(a: i32, b: i32) -> i32 {
    if a < b {
        a
    } else {
        b
    }
}

pub fn length(v: &[i32]) -> usize {
    v.len()
}

pub fn empty(v: &[i32]) -> bool {
    v.is_empty()
}

pub fn copies(v: &Vec<i32>) -> Vec<i32> {
    let a = v.clone();
    let b = a.to_vec();
    b.to_owned()
}

pub fn smallest(a: i32, b: i32) -> i32 {
    a.min(b)
}

pub fn largest(a: u8, b: u8) -> u8 {
    a.max(b)
}

pub fn magnitude(a: i64) -> i64 {
    a.abs()
}

pub fn std_min(a: i32, b: i32) -> i32 {
    std::cmp::min(a, b)
}

pub fn std_max(a: u64, b: u64) -> u64 {
    std::cmp::max(a, b + 1)
}

pub fn new_vec() -> Vec<i32> {
    let mut v = Vec::new();
    v.push(1);
    v
}

pub fn typed_new_vec() -> Vec<i32> {
    let mut v = Vec::<i32>::new();
    v.push(1);
    v
}

pub fn with_capacity(n: usize) -> Vec<usize> {
    let mut v = Vec::with_capacity(n);
    v.push(n);
    v
}

pub fn own_min(a: i32, b: i32) -> i32 {
    min(a, b)
}

pub fn first_(v: &[i32]) -> i32 {
    *v.first().unwrap()
}

pub fn last_(v: &[i32]) -> i32 {
    *v.last().unwrap()
}

pub fn get_(v: &[i32], i: usize) -> i32 {
    *v.get(i).unwrap()
}

pub fn pop_(mut v: Vec<i32>) -> i32 {
    v.pop().unwrap()
}

pub fn add_(a: i32, b: i32) -> i32 {
    a.add(b)
}

pub fn swap_(mut v: Vec<i32>) -> Vec<i32> {
    v.swap(0, 1);
    v
}

pub fn sort_(mut v: Vec<i32>) -> Vec<i32> {
    v.sort();
    v
}

pub fn contains_(v: &[i32], x: i32) -> bool {
    v.contains(&x)
}

pub fn wrapping(a: u8, b: u8) -> u8 {
    a.wrapping_add(b)
}

pub fn pow_(a: u64) -> u64 {
    a.pow(2)
}

pub fn iter_sum(v: &[i32]) -> i32 {
    v.iter().sum()
}

pub fn for_each_element(v: &[i32]) -> i32 {
    let mut s = 0;
    for x in v.iter() {
        s += x;
    }
    s
}

pub fn for_ref(v: &Vec<i32>) -> i32 {
    let mut s = 0;
    for x in v {
        s += x;
    }
    s
}

pub fn recursion(n: u32) -> u32 {
    if n == 0 {
        0
    } else {
        n + recursion(n - 1)
    }
}

pub fn helper_call(a: i32, b: i32) -> i32 {
    smallest(a, b)
}

pub fn min_of_vectors(a: Vec<i32>, b: Vec<i32>) -> Vec<i32> {
    a.min(b)
}

pub fn pushed_value(mut v: Vec<i32>) -> usize {
    let n = v.push(1);
    let _ = n;
    v.len()
}

pub fn push_to_element(mut g: Vec<Vec<i32>>) -> Vec<Vec<i32>> {
    g[0].push(1);
    g
}

pub fn unknown_elements(c: bool) -> bool {
    let mut g = Vec::new();
    if c {
        return g.len() > 1 && g[0] < g[1];
    }
    g.push(1);
    false
}

pub fn length_of_text(s: &str) -> usize {
    s.len()
}
