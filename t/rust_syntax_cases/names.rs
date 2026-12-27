// Case file of t/test_lift_rust.py: a name bound more than once. Rust gives each `let` its own scope.

pub fn block_shadow(a: i32) -> i32 {
    let x = a;
    {
        let x = 1;
        let _y = x;
    }
    x
}

pub fn loop_shadow(a: u32, n: u32) -> u32 {
    let x = a;
    let mut s = 0;
    let mut i = 0;
    while i < n {
        let x = x + 1;
        s += x;
        i += 1;
    }
    s + x
}

pub fn branch_shadow(a: i32, c: bool) -> i32 {
    let x = a;
    if c {
        let x = 5;
        return x;
    }
    x
}

pub fn rebind(a: i32) -> i32 {
    let x = a;
    let x = x + 1;
    x
}

pub fn takes_the_free_name(a: i32) -> i32 {
    let x_1 = a;
    let x = x_1;
    let x = x + 1;
    x
}

pub fn writes_result(a: i32) -> i32 {
    let result = a + 1;
    result
}

pub fn reserved(seq: i32) -> i32 {
    let _tmp = seq;
    let var = _tmp + 1;
    var
}

pub fn shadows_parameter(a: i32) -> i32 {
    let a = a + 1;
    a
}

pub fn end_name(n: usize) -> usize {
    let mut v = vec![n];
    for i in 0..v.len() {
        v.push(i);
    }
    let i_end = v.len();
    i_end
}

pub fn expression_scope(a: i32) -> i32 {
    let x = a;
    let y = {
        let x = x * 2;
        x + 1
    };
    x + y
}

pub fn underscore_twin(u_k: i32) -> i32 {
    let _k = u_k + 1;
    _k + u_k
}
