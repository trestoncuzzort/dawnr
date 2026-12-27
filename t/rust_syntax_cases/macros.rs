// Case file of t/test_rust_syntax.py: the macros the grammar helper opens, and some it leaves closed.

pub fn build(n: usize, x: i32) -> Vec<i32> {
    assert!(n < 1000, "too long: {}", n);
    let mut v = vec![x; n];
    let w = vec![1, 2, 3];
    let e: Vec<i32> = vec![];
    v.push(w[0] + e.len() as i32);
    if v.is_empty() {
        panic!("empty");
    }
    println!("{}", v.len());
    let grid = vec![vec![0; n]; 2];
    v[0] = grid[1][0];
    v
}

fn tail(a: i64) -> Vec<i64> {
    vec![a, a + 1]
}

fn others(x: i32) -> i32 {
    let y = matches!(x, 1 | 2);
    let s = format!("{x} {y}");
    std::vec![s.len() as i32][0]
}
