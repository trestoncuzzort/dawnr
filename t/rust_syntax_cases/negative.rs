// Case file of t/test_lift_rust.py: a minus sign where the grammar takes a literal and not an expression, which is a
// pattern, a bound of a range pattern and a generic argument. A function beside them is read as in any other file.
pub struct Shift<const N: i64>;

pub fn sign(x: i64) -> i64 {
    match x {
        -1 => 0,
        -9..=-2 => 1,
        5 => 2,
        _ => 3,
    }
}

pub fn below(x: f64) -> bool {
    match x {
        -1.5 => true,
        _ => false,
    }
}

pub fn shifted() -> Shift<-1> {
    Shift::<-1>
}

pub fn negated(x: i64) -> i64 {
    -1 - x
}
