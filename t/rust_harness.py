"""The Rust text compiled with a person's file, so that their function can be called one line at a time.

The person's file is kept whole and becomes the module `__dawnr_subject` (through the `path` attribute,
doc.rust-lang.org/reference/items/modules.html), so its own `fn main`, its private functions and its `mod tests`
stay as they are. After it comes a generated caller, `__dawnr_call`, that reads the arguments from one line of JSON,
calls the function and writes its answer as a Python literal. `main.rs` holds a fixed runtime (RUNTIME: reading,
showing, serving) and starts it.

The protocol is t/py_sandbox.py's: the process prints MARKER{"ready":true} once, then for each line of standard input
exactly one line, MARKER{"value":"TEXT"} or MARKER{"none":"WHY"}. The marker is new for every process and comes as
the first argument; a line without it (anything the function prints) is skipped. A function that read the marker and
forged a reply would change only its own answer, and its answer is what is compared.

Every call runs under std::panic::catch_unwind (doc.rust-lang.org/std/panic/fn.catch_unwind.html) with a panic hook
that prints nothing, so a panic is "no answer" and the next call works. An integer that does not fit the parameter's
type, and text with a lone surrogate, are read as nothing: never wrapped, never replaced.

The caller uses full paths and no macros, because the person's file may define names and macros of its own."""
from __future__ import annotations

import json
import re

import rust_read

RUNTIME = r'''pub mod __dawnr_rt {
    // Written by t/rust_harness.py. Reads arguments from one line of JSON and shows answers as Python literals.

    pub struct Parser {
        b: ::std::vec::Vec<u8>,
        i: usize,
    }

    impl Parser {
        pub fn new(line: &str) -> Parser {
            Parser { b: line.as_bytes().to_vec(), i: 0 }
        }

        fn ws(&mut self) {
            while self.i < self.b.len() && (self.b[self.i] == b' ' || self.b[self.i] == b'\t' || self.b[self.i] == b'\r' || self.b[self.i] == b'\n') {
                self.i += 1;
            }
        }

        fn eat(&mut self, c: u8) -> bool {
            self.ws();
            if self.i < self.b.len() && self.b[self.i] == c {
                self.i += 1;
                true
            } else {
                false
            }
        }

        fn word(&mut self, w: &[u8]) -> bool {
            self.ws();
            if self.b[self.i..].starts_with(w) {
                self.i += w.len();
                true
            } else {
                false
            }
        }

        /// The `[` that opens a call's arguments.
        pub fn open(&mut self) -> bool {
            self.eat(b'[')
        }

        /// The `]` that closes them, with nothing after it.
        pub fn close(&mut self) -> bool {
            if !self.eat(b']') {
                return false;
            }
            self.ws();
            self.i == self.b.len()
        }

        /// After one argument: its comma, or the `]` that close() reads.
        fn after(&mut self) -> bool {
            if self.eat(b',') {
                return true;
            }
            self.ws();
            self.i < self.b.len() && self.b[self.i] == b']'
        }

        /// An integer as its sign and size; nothing for a fraction, an exponent, or more than 128 bits.
        fn integer(&mut self) -> ::std::option::Option<(bool, u128)> {
            self.ws();
            let neg = self.i < self.b.len() && self.b[self.i] == b'-';
            if neg {
                self.i += 1;
            }
            let start = self.i;
            let mut v: u128 = 0;
            while self.i < self.b.len() && self.b[self.i].is_ascii_digit() {
                v = v.checked_mul(10)?.checked_add((self.b[self.i] - b'0') as u128)?;
                self.i += 1;
            }
            if self.i == start {
                return ::std::option::Option::None;
            }
            if self.i < self.b.len() && (self.b[self.i] == b'.' || self.b[self.i] == b'e' || self.b[self.i] == b'E') {
                return ::std::option::Option::None;
            }
            ::std::option::Option::Some((neg, v))
        }

        fn hex4(&mut self) -> ::std::option::Option<u32> {
            if self.i + 4 > self.b.len() {
                return ::std::option::Option::None;
            }
            let s = ::std::str::from_utf8(&self.b[self.i..self.i + 4]).ok()?;
            let v = u32::from_str_radix(s, 16).ok()?;
            self.i += 4;
            ::std::option::Option::Some(v)
        }
    }

    pub trait Read: Sized {
        fn read(p: &mut Parser) -> ::std::option::Option<Self>;
    }

    /// One argument and the comma after it.
    pub fn read<T: Read>(p: &mut Parser) -> ::std::option::Option<T> {
        let v = T::read(p)?;
        if p.after() {
            ::std::option::Option::Some(v)
        } else {
            ::std::option::Option::None
        }
    }

    macro_rules! __dawnr_unsigned {
        ($($t:ty),*) => {$(
            impl Read for $t {
                fn read(p: &mut Parser) -> ::std::option::Option<$t> {
                    let (neg, mag) = p.integer()?;
                    if neg && mag != 0 {
                        return ::std::option::Option::None;
                    }
                    <$t as ::std::convert::TryFrom<u128>>::try_from(mag).ok()
                }
            }
        )*};
    }

    macro_rules! __dawnr_signed {
        ($($t:ty),*) => {$(
            impl Read for $t {
                fn read(p: &mut Parser) -> ::std::option::Option<$t> {
                    let (neg, mag) = p.integer()?;
                    if !neg {
                        return <$t as ::std::convert::TryFrom<u128>>::try_from(mag).ok();
                    }
                    if mag == 0 {
                        return ::std::option::Option::Some(0);
                    }
                    let m = <$t as ::std::convert::TryFrom<u128>>::try_from(mag - 1).ok()?;
                    ::std::option::Option::Some(-m - 1)
                }
            }
        )*};
    }

    __dawnr_unsigned!(u8, u16, u32, u64, u128, usize);
    __dawnr_signed!(i8, i16, i32, i64, i128, isize);

    impl Read for bool {
        fn read(p: &mut Parser) -> ::std::option::Option<bool> {
            if p.word(b"true") {
                ::std::option::Option::Some(true)
            } else if p.word(b"false") {
                ::std::option::Option::Some(false)
            } else {
                ::std::option::Option::None
            }
        }
    }

    impl Read for ::std::string::String {
        fn read(p: &mut Parser) -> ::std::option::Option<::std::string::String> {
            if !p.eat(b'"') {
                return ::std::option::Option::None;
            }
            let mut bytes: ::std::vec::Vec<u8> = ::std::vec::Vec::new();
            loop {
                let c = *p.b.get(p.i)?;
                p.i += 1;
                match c {
                    b'"' => break,
                    b'\\' => {
                        let e = *p.b.get(p.i)?;
                        p.i += 1;
                        match e {
                            b'"' => bytes.push(b'"'),
                            b'\\' => bytes.push(b'\\'),
                            b'/' => bytes.push(b'/'),
                            b'b' => bytes.push(8),
                            b'f' => bytes.push(12),
                            b'n' => bytes.push(b'\n'),
                            b'r' => bytes.push(b'\r'),
                            b't' => bytes.push(b'\t'),
                            b'u' => {
                                let hi = p.hex4()?;
                                let code = if (0xD800..0xDC00).contains(&hi) {
                                    if p.b.get(p.i) != ::std::option::Option::Some(&b'\\') || p.b.get(p.i + 1) != ::std::option::Option::Some(&b'u') {
                                        return ::std::option::Option::None;
                                    }
                                    p.i += 2;
                                    let lo = p.hex4()?;
                                    if !(0xDC00..0xE000).contains(&lo) {
                                        return ::std::option::Option::None;
                                    }
                                    0x10000 + ((hi - 0xD800) << 10) + (lo - 0xDC00)
                                } else if (0xDC00..0xE000).contains(&hi) {
                                    return ::std::option::Option::None;
                                } else {
                                    hi
                                };
                                let ch = ::std::char::from_u32(code)?;
                                let mut buf = [0u8; 4];
                                bytes.extend_from_slice(ch.encode_utf8(&mut buf).as_bytes());
                            }
                            _ => return ::std::option::Option::None,
                        }
                    }
                    _ => bytes.push(c),
                }
            }
            ::std::string::String::from_utf8(bytes).ok()
        }
    }

    impl<T: Read> Read for ::std::vec::Vec<T> {
        fn read(p: &mut Parser) -> ::std::option::Option<::std::vec::Vec<T>> {
            if !p.eat(b'[') {
                return ::std::option::Option::None;
            }
            let mut v = ::std::vec::Vec::new();
            if p.eat(b']') {
                return ::std::option::Option::Some(v);
            }
            loop {
                v.push(T::read(p)?);
                if p.eat(b',') {
                    continue;
                }
                if p.eat(b']') {
                    return ::std::option::Option::Some(v);
                }
                return ::std::option::Option::None;
            }
        }
    }

    macro_rules! __dawnr_read_tuple {
        ($($t:ident $v:ident),+) => {
            impl<$($t: Read),+> Read for ($($t,)+) {
                fn read(p: &mut Parser) -> ::std::option::Option<($($t,)+)> {
                    if !p.eat(b'[') {
                        return ::std::option::Option::None;
                    }
                    let mut first = true;
                    $(
                        if !first && !p.eat(b',') {
                            return ::std::option::Option::None;
                        }
                        first = false;
                        let $v = <$t as Read>::read(p)?;
                    )+
                    if !p.eat(b']') {
                        return ::std::option::Option::None;
                    }
                    ::std::option::Option::Some(($($v,)+))
                }
            }
        };
    }

    __dawnr_read_tuple!(A a);
    __dawnr_read_tuple!(A a, B b);
    __dawnr_read_tuple!(A a, B b, C c);
    __dawnr_read_tuple!(A a, B b, C c, D d);
    __dawnr_read_tuple!(A a, B b, C c, D d, E e);
    __dawnr_read_tuple!(A a, B b, C c, D d, E e, F f);

    pub trait Show {
        fn show(&self, out: &mut ::std::string::String);
    }

    pub fn show<T: Show + ?Sized>(v: &T, out: &mut ::std::string::String) {
        v.show(out)
    }

    macro_rules! __dawnr_show_int {
        ($($t:ty),*) => {$(
            impl Show for $t {
                fn show(&self, out: &mut ::std::string::String) {
                    out.push_str(&::std::string::ToString::to_string(self));
                }
            }
        )*};
    }

    __dawnr_show_int!(i8, i16, i32, i64, i128, isize, u8, u16, u32, u64, u128, usize);

    impl Show for bool {
        fn show(&self, out: &mut ::std::string::String) {
            out.push_str(if *self { "True" } else { "False" });
        }
    }

    impl Show for str {
        fn show(&self, out: &mut ::std::string::String) {
            out.push('\'');
            for c in self.chars() {
                match c {
                    '\\' => out.push_str("\\\\"),
                    '\'' => out.push_str("\\'"),
                    '\n' => out.push_str("\\n"),
                    '\r' => out.push_str("\\r"),
                    '\t' => out.push_str("\\t"),
                    ' '..='~' => out.push(c),
                    _ => {
                        let n = c as u32;
                        if n < 0x100 {
                            out.push_str(&format!("\\x{:02x}", n));
                        } else if n < 0x10000 {
                            out.push_str(&format!("\\u{:04x}", n));
                        } else {
                            out.push_str(&format!("\\U{:08x}", n));
                        }
                    }
                }
            }
            out.push('\'');
        }
    }

    impl Show for ::std::string::String {
        fn show(&self, out: &mut ::std::string::String) {
            self.as_str().show(out)
        }
    }

    impl<T: Show> Show for [T] {
        fn show(&self, out: &mut ::std::string::String) {
            out.push('[');
            for (i, x) in self.iter().enumerate() {
                if i > 0 {
                    out.push_str(", ");
                }
                x.show(out);
            }
            out.push(']');
        }
    }

    impl<T: Show> Show for ::std::vec::Vec<T> {
        fn show(&self, out: &mut ::std::string::String) {
            self.as_slice().show(out)
        }
    }

    impl<T: Show> Show for ::std::option::Option<T> {
        fn show(&self, out: &mut ::std::string::String) {
            match *self {
                ::std::option::Option::Some(ref x) => x.show(out),
                ::std::option::Option::None => out.push_str("None"),
            }
        }
    }

    impl<'a, T: Show + ?Sized> Show for &'a T {
        fn show(&self, out: &mut ::std::string::String) {
            (**self).show(out)
        }
    }

    impl<'a, T: Show + ?Sized> Show for &'a mut T {
        fn show(&self, out: &mut ::std::string::String) {
            (**self).show(out)
        }
    }

    macro_rules! __dawnr_show_tuple {
        ($($t:ident $i:tt),+) => {
            impl<$($t: Show),+> Show for ($($t,)+) {
                fn show(&self, out: &mut ::std::string::String) {
                    out.push('(');
                    let mut n = 0;
                    $(
                        if n > 0 {
                            out.push_str(", ");
                        }
                        self.$i.show(out);
                        n += 1;
                    )+
                    if n == 1 {
                        out.push(',');
                    }
                    out.push(')');
                }
            }
        };
    }

    __dawnr_show_tuple!(A 0);
    __dawnr_show_tuple!(A 0, B 1);
    __dawnr_show_tuple!(A 0, B 1, C 2);
    __dawnr_show_tuple!(A 0, B 1, C 2, D 3);
    __dawnr_show_tuple!(A 0, B 1, C 2, D 3, E 4);
    __dawnr_show_tuple!(A 0, B 1, C 2, D 3, E 4, F 5);

    pub enum Reply {
        Value(::std::string::String),
        NoAnswer(&'static str),
        Unfit(usize),
    }

    fn json_text(s: &str) -> ::std::string::String {
        let mut o = ::std::string::String::new();
        for c in s.chars() {
            match c {
                '"' => o.push_str("\\\""),
                '\\' => o.push_str("\\\\"),
                c if (c as u32) < 0x20 => o.push_str(&format!("\\u{:04x}", c as u32)),
                c => o.push(c),
            }
        }
        o
    }

    fn say(marker: &str, text: &str) {
        use ::std::io::Write;
        let stdout = ::std::io::stdout();
        let mut o = stdout.lock();
        // The newline first ends any line the function left open.
        let _ = write!(o, "\n{}{}\n", marker, text);
        let _ = o.flush();
    }

    /// Answer each line of standard input with exactly one marked line.
    pub fn serve(call: fn(&mut Parser) -> Reply) {
        use ::std::io::BufRead;
        let marker = ::std::env::args().nth(1).unwrap_or_default();
        ::std::panic::set_hook(::std::boxed::Box::new(|_| {}));
        say(&marker, "{\"ready\":true}");
        let stdin = ::std::io::stdin();
        let mut line = ::std::string::String::new();
        loop {
            line.clear();
            match stdin.lock().read_line(&mut line) {
                ::std::result::Result::Ok(0) | ::std::result::Result::Err(_) => break,
                ::std::result::Result::Ok(_) => {}
            }
            let mut p = Parser::new(line.trim_end());
            let reply = ::std::panic::catch_unwind(::std::panic::AssertUnwindSafe(|| call(&mut p)));
            let text = match reply {
                ::std::result::Result::Ok(Reply::Value(v)) => format!("{{\"value\":\"{}\"}}", json_text(&v)),
                ::std::result::Result::Ok(Reply::NoAnswer(why)) => format!("{{\"none\":\"{}\"}}", why),
                ::std::result::Result::Ok(Reply::Unfit(n)) => format!("{{\"none\":\"argument {} does not fit\"}}", n),
                ::std::result::Result::Err(_) => ::std::string::String::from("{\"none\":\"panic\"}"),
            };
            say(&marker, &text);
        }
    }
}
'''


class Unfit(Exception):
    """A Python value that is not of the parameter's shape, so it is not sent at all."""


# Rust's keywords, strict and reserved (the Rust Reference, "Keywords"). The reader drops the `r#` of a raw identifier,
# so a function with one of these names was written with it.
KEYWORDS = frozenset(("abstract as async await become box break const continue do dyn else enum extern false final fn for gen if impl in let loop macro "
                      "match mod move mut override priv pub ref return static struct trait true try type typeof unsafe unsized use virtual where while "
                      "yield").split())


def _str_reference(written: str) -> bool:
    """Whether a parameter written `&str` (with or without a lifetime) is meant: it is passed as `.as_str()`."""
    return re.sub(r"^&\s*('\w+\s*)?", "", written).strip() == "str"


def _outlives_the_call(written: str) -> bool:
    """Whether a reference parameter is written `&'static`, which no local of the caller can be borrowed for."""
    return re.match(r"^&\s*'static\b", written) is not None


def _borrowed(i: int, written: str) -> str:
    """Argument `i` as the reference that its parameter asks for. One that has to outlive the call is leaked."""
    if _outlives_the_call(written):
        leak = "::std::boxed::Box::leak"
        return f"{leak}(a{i}.into_boxed_str())" if _str_reference(written) else f"&*{leak}(::std::boxed::Box::new(a{i}))"
    return f"a{i}.as_str()" if _str_reference(written) else f"&a{i}"


def glue(function: dict) -> str:
    """The caller of `function` (from rust_read.read_function), as Rust text for the end of the person's file."""
    rust, fn = function["rust"], function["fn"]
    reply = "crate::__dawnr_rt::Reply"
    lines = ["pub fn __dawnr_call(p: &mut crate::__dawnr_rt::Parser) -> crate::__dawnr_rt::Reply {",
             f"    if !p.open() {{ return {reply}::Unfit(0); }}"]
    passed, changed = [], []
    for i, param in enumerate(rust["params"]):
        mut = "mut " if param["by"] == "mut" else ""
        lines.append(f"    let {mut}a{i}: {rust_read.owned(param['type'])} = match crate::__dawnr_rt::read(p) "
                     f"{{ ::std::option::Option::Some(v) => v, ::std::option::Option::None => return {reply}::Unfit({i + 1}) }};")
        if param["by"] == "mut":
            passed.append(f"&mut a{i}")
            changed.append(f"a{i}")
        elif param["by"] == "ref":
            passed.append(_borrowed(i, param["written"]))
        else:
            passed.append(f"a{i}")
    lines.append(f"    if !p.close() {{ return {reply}::Unfit(0); }}")
    turbofish = "::<" + ", ".join("i64" for _ in rust["generics"]) + ">" if rust["generics"] else ""
    call = f"self::{'r#' if fn in KEYWORDS else ''}{fn}{turbofish}({', '.join(passed)})"
    returns = rust["returns"]
    value = returns["of"] if returns["k"] == "result" else returns
    if returns["k"] == "unit":
        lines.append(f"    {call};")
    else:
        lines.append(f"    let r = {call};")
        if returns["k"] == "result":
            lines.append(f"    let r = match r {{ ::std::result::Result::Ok(v) => v, ::std::result::Result::Err(_) => "
                         f"return {reply}::NoAnswer(\"returned Err\") }};")
    lines.append("    let mut out = ::std::string::String::new();")
    shown = ([] if value["k"] == "unit" else ["r"]) + changed
    if len(shown) == 1:
        lines.append(f"    crate::__dawnr_rt::show(&{shown[0]}, &mut out);")
    else:
        # Part by part: a returned value may still borrow a changed argument, so neither is moved.
        lines.append('    out.push_str("(");')
        for j, name in enumerate(shown):
            if j:
                lines.append('    out.push_str(", ");')
            lines.append(f"    crate::__dawnr_rt::show(&{name}, &mut out);")
        lines.append('    out.push_str(")");')
    lines.append(f"    {reply}::Value(out)")
    lines.append("}")
    return "\n".join(lines) + "\n"


def _from_its_root(source: str) -> str:
    """The file with each `crate::` path in it read from the file itself, which stands in a module here and not at the
    root of the crate. A macro's path keeps the root, where `#[macro_export]` puts a macro."""
    toks, out, done = rust_read.tokenize(source), [], 0
    for k, t in enumerate(toks):
        if t.kind != "id" or t.text != "crate" or k + 1 == len(toks) or toks[k + 1].text != "::":
            continue
        end = k + 1
        while end + 1 < len(toks) and toks[end].text == "::" and toks[end + 1].kind == "id":
            end += 2
        if end < len(toks) and toks[end].text == "!":
            continue
        out.append(source[done:t.end] + "::__dawnr_subject")
        done = t.end
    return "".join(out) + source[done:]


def subject_rs(source: str, function: dict) -> str:
    """The person's file with the caller after it. Only a `crate::` path in it is changed."""
    return _from_its_root(source) + "\n" + glue(function)


def main_rs() -> str:
    """The crate root: the runtime, the person's file as a module, and `fn main` serving its caller."""
    return (RUNTIME + '\n#[path = "subject.rs"]\nmod __dawnr_subject;\n\n'
            "fn main() {\n    crate::__dawnr_rt::serve(crate::__dawnr_subject::__dawnr_call);\n}\n")


def _crossing(value: object, ty: dict) -> object:
    k = ty["k"]
    if k == "int" and isinstance(value, int) and not isinstance(value, bool):
        return value
    if k == "bool" and isinstance(value, bool):
        return value
    if k == "str" and isinstance(value, str):
        return value
    if k == "seq" and isinstance(value, (list, tuple)):
        return [_crossing(v, ty["of"]) for v in value]
    if k == "tuple" and isinstance(value, (list, tuple)) and len(value) == len(ty["of"]):
        return [_crossing(v, t) for v, t in zip(value, ty["of"])]
    raise Unfit(f"{value!r} is not of the shape `{k}`")


def arguments(args: list, function: dict) -> str:
    """One JSON line for one call. Only the shape is checked here (a list or a tuple for a Vec, a slice or a tuple;
    a bool is not an integer); whether an integer fits its type is the Rust side's check, so one rule decides it."""
    params = function["rust"]["params"]
    if not isinstance(args, (list, tuple)) or len(args) != len(params):
        raise Unfit(f"{len(params)} argument(s) wanted")
    return json.dumps([_crossing(a, p["type"]) for a, p in zip(args, params)])
