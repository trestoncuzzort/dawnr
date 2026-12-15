//! The grammar helper of t/rust_syntax.py.
//!
//! It reads the text of one Rust file on standard input and writes the file's syntax tree on standard output as one
//! line of JSON. It only parses: nothing in the file is compiled, expanded or run.
//!
//! The tree is the one `syn-serde` prints for `syn`'s `File`, with one change. A use of one of the standard macros
//! named in OPENED (or of `vec!`), written with its bare name and with no attribute on it, becomes an ordinary call
//! to the reserved path `__dawnr_macro::NAME` whose arguments are the macro's own, so a reader of the tree sees
//! inside it:
//!
//!     vec![a, b]            __dawnr_macro::vec_list(a, b)
//!     vec![x; n]            __dawnr_macro::vec_repeat(x, n)
//!     assert!(c, "m", k)    __dawnr_macro::assert(c, "m", k)
//!
//! Every other macro stays a macro node with its raw tokens, and so does a listed one whose tokens are not a list
//! of expressions. A file that already uses the reserved name is refused, so a call to that path in the tree can
//! only have come from here.
//!
//! Exit status: 0 with the JSON; 2 when standard input is not UTF-8 text; 3 for a file that does not parse (the
//! message names the line); 4 for a file that uses the reserved name; 70 when the helper itself failed.
use std::io::{self, Read, Write};
use std::{process, thread};

use syn::parse::ParseStream;
use syn::punctuated::Punctuated;
use syn::visit_mut::{self, VisitMut};
use syn::{Expr, ExprCall, ExprPath, Ident, Item, Macro, Path, PathSegment, Stmt, Token};

/// The version of what is written. t/rust_syntax.py refuses a helper that writes another.
const FORMAT: u32 = 1;
const MARK: &str = "__dawnr_macro";
/// Standard macros whose arguments are a comma-separated list of expressions. `vec!` has its two forms below.
const OPENED: &[&str] = &[
    "assert",
    "assert_eq",
    "assert_ne",
    "debug_assert",
    "debug_assert_eq",
    "debug_assert_ne",
    "panic",
    "unreachable",
    "unimplemented",
    "todo",
];
/// Parsing, the pass below and printing all recurse once per level of nesting in the file.
const STACK: usize = 256 << 20;

/// The macro's name when it is written as one bare word: `vec!`, never `std::vec!`.
fn bare_name(mac: &Macro) -> Option<String> {
    if mac.path.leading_colon.is_none() && mac.path.segments.len() == 1 {
        let segment = &mac.path.segments[0];
        if segment.arguments.is_none() {
            return Some(segment.ident.to_string());
        }
    }
    None
}

/// The call `__dawnr_macro::name(args)`.
fn call(name: &str, args: Vec<Expr>) -> Expr {
    let span = proc_macro2::Span::call_site();
    let mut segments = Punctuated::<PathSegment, Token![::]>::new();
    segments.push(PathSegment::from(Ident::new(MARK, span)));
    segments.push(PathSegment::from(Ident::new(name, span)));
    let func = Expr::Path(ExprPath { attrs: Vec::new(), qself: None, path: Path { leading_colon: None, segments } });
    let mut list = Punctuated::<Expr, Token![,]>::new();
    for arg in args {
        list.push(arg);
    }
    Expr::Call(ExprCall { attrs: Vec::new(), func: Box::new(func), paren_token: Default::default(), args: list })
}

/// What a listed macro becomes, or None for any other macro and for tokens that are not the expected list.
fn open(mac: &Macro) -> Option<Expr> {
    let name = bare_name(mac)?;
    if name == "vec" {
        if let Ok(list) = mac.parse_body_with(Punctuated::<Expr, Token![,]>::parse_terminated) {
            return Some(call("vec_list", list.into_iter().collect()));
        }
        let repeat = mac.parse_body_with(|input: ParseStream| {
            let value: Expr = input.parse()?;
            input.parse::<Token![;]>()?;
            let count: Expr = input.parse()?;
            Ok((value, count))
        });
        return match repeat {
            Ok((value, count)) => Some(call("vec_repeat", vec![value, count])),
            Err(_) => None,
        };
    }
    if OPENED.contains(&name.as_str()) {
        let list = mac.parse_body_with(Punctuated::<Expr, Token![,]>::parse_terminated).ok()?;
        return Some(call(&name, list.into_iter().collect()));
    }
    None
}

struct Opener {
    count: usize,
}

impl VisitMut for Opener {
    fn visit_expr_mut(&mut self, e: &mut Expr) {
        let new = match e {
            Expr::Macro(m) if m.attrs.is_empty() => open(&m.mac),
            _ => None,
        };
        if let Some(new) = new {
            *e = new;
            self.count += 1;
        }
        // The arguments of an opened macro are visited here, so a macro inside one is opened too.
        visit_mut::visit_expr_mut(self, e);
    }

    fn visit_stmt_mut(&mut self, s: &mut Stmt) {
        let new = match s {
            Stmt::Macro(m) if m.attrs.is_empty() => open(&m.mac).map(|e| (e, m.semi_token.take())),
            _ => None,
        };
        if let Some((e, semicolon)) = new {
            *s = Stmt::Expr(e, semicolon);
            self.count += 1;
        }
        visit_mut::visit_stmt_mut(self, s);
    }
}

fn run(text: &str) -> i32 {
    if text.contains(MARK) {
        eprintln!("the file uses the reserved name {MARK}");
        return 4;
    }
    let mut file = match syn::parse_file(text) {
        Ok(file) => file,
        Err(e) => {
            eprintln!("parse error at line {}: {e}", e.span().start().line);
            return 3;
        }
    };
    let mut opener = Opener { count: 0 };
    opener.visit_file_mut(&mut file);
    let functions: Vec<serde_json::Value> = file
        .items
        .iter()
        .filter_map(|item| match item {
            Item::Fn(f) => {
                Some(serde_json::json!({"fn": f.sig.ident.to_string(), "line": f.sig.ident.span().start().line}))
            }
            _ => None,
        })
        .collect();
    let tree = match serde_json::to_value(syn_serde::Syn::to_adapter(&file)) {
        Ok(tree) => tree,
        Err(e) => {
            eprintln!("the tree could not be written: {e}");
            return 70;
        }
    };
    let out = serde_json::json!({
        "format": FORMAT,
        "macros rewritten": opener.count,
        "functions": functions,
        "file": tree,
    });
    let mut stdout = io::stdout().lock();
    if serde_json::to_writer(&mut stdout, &out).is_err() || stdout.write_all(b"\n").is_err() {
        return 70;
    }
    0
}

fn main() {
    let mut text = String::new();
    if io::stdin().read_to_string(&mut text).is_err() {
        eprintln!("standard input is not UTF-8 text");
        process::exit(2);
    }
    let worker = thread::Builder::new().stack_size(STACK).spawn(move || run(&text));
    let code = match worker.map(|w| w.join()) {
        Ok(Ok(code)) => code,
        _ => 70,
    };
    process::exit(code);
}
