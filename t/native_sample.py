#!/usr/bin/env python3
"""Run a case's harness natively over many generated inputs, under ASan and UBSan.

    python3 t/native_sample.py CASE_DIR --variant fixed --count 1000000 --out NEW_DIR

A `complete` verdict rests on CBMC's models, and a counterexample is the only result the real code ever sees. This compiles the
same prelude, definitions and harness natively, so that the real C library and compiler get a say over the case's whole
domain: not proof, a sample of it. An assumption rejects a draw. A failed assertion is counted and its input kept. A sanitizer
report or a stop ends the run and names the input.

Prior art: libFuzzer's in-process loop (llvm.org/docs/LibFuzzer.html), without coverage feedback, because this samples the stated
domain. __sanitizer_set_death_callback and handle_abort: github.com/google/sanitizers/wiki/SanitizerCommonFlags.
Lengths come in tiers, as AFL++ picks its block sizes from small, medium and large caps (AFLplusplus include/config.h, HAVOC_BLK_* at lines 270-283,
and afl-fuzz-one.c, choose_block_len) and Hypothesis draws a collection's length from a chosen mean with a cap (hypothesis internal/conjecture/utils.py,
_calc_p_continue). Words are the string literals of the unit, as Hypothesis collects the literal constants of a module as extra draw values
(hypothesis internal/constants_ast.py: at most 1024, strings of at most 20 characters) and libFuzzer takes a dictionary of keywords (llvm.org/docs/LibFuzzer.html,
Dictionaries) that fuzztest splices into an input (fuzztest internal/domains/container_of_impl.h, the mutation that copies from a comparison dictionary).
A draw starts from the program's first state because AFL++'s persistent mode needs a state that is "completely reset" between runs, else "the fuzz target keeps
state" (AFLplusplus instrumentation/README.persistent_mode.md). Here the executable's .data and .bss are copied once at startup and written back before each draw.
The sampler stops drawing when the heap passes a limit, read from __sanitizer_get_heap_size (compiler-rt/include/sanitizer/allocator_interface.h in
github.com/llvm/llvm-project: the bytes the allocator mapped, freed blocks included), which needs no file and no C library name.
The copy is in a function marked no_sanitize (gcc.gnu.org/onlinedocs/gcc-13.3.0/gcc/Common-Function-Attributes.html, no_sanitize and no_sanitize_address), so that
AddressSanitizer neither checks it nor reports the red zones between globals. _edata, __bss_start, _end, etext and __executable_start come from GNU ld's default
script (`ld --verbose`), __data_start from glibc's crt1.o; the block copy is x86's rep movsb with the register constraints D, S and c
(gcc.gnu.org/onlinedocs/gcc-13.3.0/gcc/Machine-Constraints.html).
INVENTED: the heap limit and how often it is read, the mix of values drawn, the tiers' shares, the share of draws that use words and how a word is padded; t/PREDICT-2026-11-05-native-sample.md measures the mix.

A case that links project files (native_case.py) is compiled with them. A function that none of them defines gets a stub, and a
draw that reaches one is ended there and counted: the other draws run on, and the status is `reached_no_body` when no failure
was found. A stub is not a finding.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_case as cases
import native_check as native
import native_run

FORMAT = "dawnr-native-sample-v2"
OPTIONS = r'''
const char *__asan_default_options(void) { return "detect_leaks=0:handle_abort=1:allocator_may_return_null=1"; }
const char *__ubsan_default_options(void) { return "print_stacktrace=0"; }
'''
# The sampler follows the exact native preprocessor output in one translation unit, so none of its text is preprocessed: no directive and no macro.
# The linker's symbols get C names of the gate's own through asm labels (gcc.gnu.org/onlinedocs/gcc/Asm-Labels.html), so `etext` in the code under
# check is another name.
RUNTIME = r"""
extern int atexit(void (*)(void));
extern int dprintf(int, const char *, ...);
extern void *malloc(dawnr_size_t);
extern void *memcpy(void *, const void *, dawnr_size_t);
extern unsigned long long strtoull(const char *, char **, int);
extern void __sanitizer_set_death_callback(void (*)(void));
extern dawnr_size_t __sanitizer_get_heap_size(void);
extern void __asan_init(void);
extern char dawnr_text_low __asm__("__executable_start"), dawnr_text_high __asm__("etext");
extern char dawnr_data_low __asm__("__data_start"), dawnr_data_high __asm__("_edata");
extern char dawnr_bss_low __asm__("__bss_start"), dawnr_bss_high __asm__("_end");
"""
# Everything the sampler itself keeps is in this one object, so that writing the program's data back leaves it alone, and so that the drawn inputs,
# which are overwritten in each draw, do not each carry an AddressSanitizer red zone into the range that is written back.
LOOP = r"""
static struct {
    void *jump[5];
    unsigned long long state, ran, rejected, failures, shown, draw_number;
    int inside, failed_this_draw, profile, profiles;
    unsigned long long values[COUNT + 1];
    unsigned char *snapshot;
    dawnr_size_t data_bytes, bss_bytes, reset_bytes;
NO_BODY_FIELDS
    struct { INPUTS } in;
} dawnr_k;
static const char *const dawnr_names[] = {NAMES};
/* For an element of a string or an array: the scalar that holds its length, and its place. Only the elements inside the length were passed. */
static const int dawnr_owner[] = {OWNERS};
static const int dawnr_position[] = {POSITIONS};

static void dawnr_show_input(const char *label)
{
    dprintf(1, "\n%s %s draw %llu:", dawnr_mark, label, dawnr_k.draw_number);
    for (int i = 0; i < COUNT; ++i) {
        if (dawnr_owner[i] >= 0 && (unsigned long long)dawnr_position[i] >= dawnr_k.values[dawnr_owner[i]]) {
            continue;
        }
        dprintf(1, " %s=%llx", dawnr_names[i], dawnr_k.values[i]);
    }
    dprintf(1, "\n");
}

static void dawnr_failure(const char *name)
{
    ++dawnr_k.failures;
    dawnr_k.failed_this_draw = 1;
    if (dawnr_k.shown++ < 20) {
        dprintf(1, "\n%s native-sample: assertion failed: %s\n", dawnr_mark, name);
        dawnr_show_input("native-sample: input");
    }
}

static void dawnr_on_death(void)
{
    dawnr_show_input("native-sample: died on");
}

/* UBSan reports through this hook and does not call the death callback (compiler-rt's ubsan_diag). */
void __ubsan_on_report(void)
{
    dawnr_show_input("native-sample: died on");
}

static void dawnr_at_exit(void)
{
    if (dawnr_k.inside) {
        dawnr_show_input("native-sample: stopped on");
    }
}

/* xorshift64*, from Vigna, arXiv:1402.6246: a seeded stream, so a run can be repeated. */
static unsigned long long dawnr_random(void)
{
    dawnr_k.state ^= dawnr_k.state >> 12;
    dawnr_k.state ^= dawnr_k.state << 25;
    dawnr_k.state ^= dawnr_k.state >> 27;
    return dawnr_k.state * 2685821657736338717ULL;
}

/* Edges of a type, small values and uniform ones, and for a byte, the text that parsers read. */
static unsigned long long dawnr_draw(int bytes)
{
    static const unsigned long long edges[] = {0, 1, 2, 3, 7, 8, 10, 15, 16, 31, 32, 63, 64, 100, 127, 128, 255, 256, 1023, 1024, 32767, 32768, 65535, 65536,
                                               2147483647ULL, 2147483648ULL, 4294967295ULL, 4294967296ULL, 9223372036854775807ULL, 9223372036854775808ULL, 18446744073709551615ULL, 18446744073709551614ULL};
    static const char text[] = "0123456789 +-\t\nabfxzAFXZ.%";
    unsigned long long pick = dawnr_random() >> 8, value;
    /* Drawing each byte alone rarely satisfies a harness that needs several digits at once, so a whole draw can lean one way. */
    if (dawnr_k.profile == 1 && bytes == 1) {
        return (unsigned long long)'0' + (pick >> 8) % 10;
    }
    if (dawnr_k.profile == 2 && bytes == 1) {
        return (unsigned char)text[(pick >> 8) % (sizeof text - 1)];
    }
    if (dawnr_k.profile == 3) {
        return (pick >> 8) % 16;
    }
    switch (pick % 8) {
    case 0: case 1: case 2:
        value = edges[(pick >> 8) % (sizeof edges / sizeof *edges)];
        break;
    case 3:
        value = dawnr_random() >> 60;
        break;
    case 4: case 5:
        value = bytes == 1 ? (unsigned char)text[(pick >> 8) % (sizeof text - 1)] : dawnr_random() >> (64 - 8 * (((pick >> 8) % 8) + 1));
        break;
    default:
        value = dawnr_random();
        break;
    }
    return bytes >= 8 ? value : value & ((1ULL << (8 * bytes)) - 1);
}

static unsigned long long dawnr_between(unsigned long long low, unsigned long long high)
{
    return low + dawnr_random() % (high - low + 1);
}

/* A length is small (up to 8 above its minimum) about half the time, anywhere in its range in 7 draws of 16, and exactly its maximum in 1 of 16: uniform over
   0..200 is almost always long, and a short input is where a parser's own checks and a harness's equalities are met. */
static unsigned long long dawnr_length(unsigned long long low, unsigned long long high)
{
    unsigned long long pick = dawnr_random() >> 8, small = low + 8 < high ? low + 8 : high;
    if (pick % 16 == 15) {
        return high;
    }
    return pick % 16 < 8 ? dawnr_between(low, small) : dawnr_between(low, high);
}

static unsigned long long dawnr_not_zero(int bytes)
{
    unsigned long long value = dawnr_draw(bytes);
    return value ? value : 97;
}

/* The program's writable data, as it was before the first draw. The copy has no instrumentation and calls no memcpy: the range holds AddressSanitizer's red
   zones between globals, which a checked or an intercepted copy reports. */
static __attribute__((noinline, no_sanitize("address", "undefined"))) void dawnr_copy(volatile unsigned char *to, const volatile unsigned char *from, dawnr_size_t size)
{
COPY_BODY}

/* One range, without the sampler's own object if that lies inside it. */
static __attribute__((noinline, no_sanitize("address", "undefined"))) void dawnr_move_range(unsigned char *low, unsigned char *high, unsigned char *copy, int save)
{
    unsigned char *own_low = (unsigned char *)&dawnr_k, *own_high = own_low + sizeof dawnr_k;
    unsigned char *cut_low = own_low < low ? low : own_low > high ? high : own_low;
    unsigned char *cut_high = own_high > high ? high : own_high < low ? low : own_high;
    if (cut_high < cut_low) {
        cut_high = cut_low;
    }
    unsigned char *starts[2] = {low, cut_high}, *ends[2] = {cut_low, high};
    for (int piece = 0; piece < 2; ++piece) {
        unsigned char *at = copy + (starts[piece] - low);
        if (ends[piece] > starts[piece]) {
            if (save) {
                dawnr_copy(at, starts[piece], (dawnr_size_t)(ends[piece] - starts[piece]));
            } else {
                dawnr_copy(starts[piece], at, (dawnr_size_t)(ends[piece] - starts[piece]));
            }
        }
    }
}

static __attribute__((noinline, no_sanitize("address", "undefined"))) void dawnr_move_data(int save)
{
    dawnr_move_range((unsigned char *)&dawnr_data_low, (unsigned char *)&dawnr_data_high, dawnr_k.snapshot, save);
    dawnr_move_range((unsigned char *)&dawnr_bss_low, (unsigned char *)&dawnr_bss_high, dawnr_k.snapshot + dawnr_k.data_bytes, save);
}

/* A sanitizer runtime that is linked into the executable (clang's default, gcc's with -static-libasan) keeps its own state in the same .data and .bss, and writing
   that back would undo its allocator. Then nothing is written back, and reset_bytes says 0. A shared runtime is mapped elsewhere. An executable that is not
   position independent gets the address of a stub of its own for the function, and reads as linked in: nothing is written back there either. */
static int dawnr_runtime_is_in_program(void)
{
    dawnr_size_t at = (dawnr_size_t)&__asan_init;
    return at >= (dawnr_size_t)&dawnr_text_low && at < (dawnr_size_t)&dawnr_text_high;
}

static void dawnr_keep_first_state(int reset)
{
    dawnr_k.data_bytes = (dawnr_size_t)((dawnr_size_t)&dawnr_data_high - (dawnr_size_t)&dawnr_data_low);
    dawnr_k.bss_bytes = (dawnr_size_t)((dawnr_size_t)&dawnr_bss_high - (dawnr_size_t)&dawnr_bss_low);
    if (!reset || dawnr_k.data_bytes + dawnr_k.bss_bytes > RESET_LIMIT || dawnr_runtime_is_in_program()) {
        return;
    }
    dawnr_k.snapshot = malloc(dawnr_k.data_bytes + dawnr_k.bss_bytes);
    if (dawnr_k.snapshot != 0) {
        dawnr_move_data(1);
        dawnr_k.reset_bytes = dawnr_k.data_bytes + dawnr_k.bss_bytes;
    }
}
"""
# Strings of the unit and what is put around one: used only when the unit has a string literal and an input of bytes. The bytes are written as numbers, so
# that no text of the code under check stands in the sampler.
WORDS = r"""
struct dawnr_word { const unsigned char *text; dawnr_size_t size; };
WORD_BYTES
static const struct dawnr_word dawnr_words[] = {WORD_TABLE};

/* A word, in a quarter of the draws bare, else after or before or between up to 8 drawn bytes each, cut to the range of lengths. Fills the length and the
   elements as the scalars that will be passed: the record of the draw is made from them. */
static void dawnr_fill_word(unsigned long long *length, unsigned long long *elements, unsigned long long low, unsigned long long high, int terminated)
{
    const struct dawnr_word *word = &dawnr_words[dawnr_random() % (sizeof dawnr_words / sizeof *dawnr_words)];
    unsigned long long pick = dawnr_random() >> 8, before = 0, after = 0, size = word->size, total, extra, cut, at = 0;
    if (pick & 1) {
        before = 1 + (pick >> 1) % 8;
    }
    if (pick & 0x100) {
        after = 1 + (pick >> 9) % 8;
    }
    total = before + size + after;
    if (total > high) {
        extra = total - high;
        cut = extra < after ? extra : after;
        after -= cut;
        extra -= cut;
        cut = extra < before ? extra : before;
        before -= cut;
        extra -= cut;
        size -= extra;
    }
    total = before + size + after;
    if (total < low) {
        after += low - total;
        total = low;
    }
    for (unsigned long long i = 0; i < before; ++i) {
        elements[at++] = terminated ? dawnr_not_zero(1) : dawnr_draw(1);
    }
    for (unsigned long long i = 0; i < size; ++i) {
        elements[at++] = word->text[i];
    }
    for (unsigned long long i = 0; i < after; ++i) {
        elements[at++] = terminated ? dawnr_not_zero(1) : dawnr_draw(1);
    }
    *length = total;
}
"""
MAIN = r"""
int main(int argc, char **argv)
{
    if (argc != 6) {
        return 2;
    }
    dawnr_take_mark(argv[5]);
    unsigned long long total = strtoull(argv[1], 0, 10), heap_limit = strtoull(argv[3], 0, 10);
    int memory_stop = 0;
    dawnr_k.state = strtoull(argv[2], 0, 10) * 2 + 1;
    __sanitizer_set_death_callback(dawnr_on_death);
    atexit(dawnr_at_exit);
    dawnr_k.profiles = PROFILES;
    dawnr_keep_first_state(argv[4][0] == '1');
    dprintf(1, "\n%s native-sample: reset_bytes %zu\n", dawnr_mark, dawnr_k.reset_bytes);
    for (dawnr_k.draw_number = 0; dawnr_k.draw_number < total; ++dawnr_k.draw_number) {
        if (dawnr_k.draw_number % 256 == 255 && __sanitizer_get_heap_size() >> 20 > heap_limit) {
            memory_stop = 1;
            break;
        }
        if (dawnr_k.snapshot != 0) {
            dawnr_move_data(0);
        }
        dawnr_k.profile = dawnr_k.profiles == 4 ? (int)(dawnr_random() >> 62) : (int)((dawnr_random() >> 32) % (unsigned long long)dawnr_k.profiles);
DRAWS
        dawnr_k.failed_this_draw = 0;
        dawnr_k.inside = 1;
        if (__builtin_setjmp(dawnr_k.jump) == 0) {
            dawnr_body(ARGUMENTS);
            ++dawnr_k.ran;
        } else REJECTION{
            ++dawnr_k.rejected;
        }
        dawnr_k.inside = 0;
    }
    dprintf(1, "\n%s {\"draws\": %llu, \"reached_the_end\": %llu, \"rejected\": %llu, \"failed_assertions\": %llu, \"memory_stop\": %d, \"reset_bytes\": %zu}\n", dawnr_mark, dawnr_k.draw_number, dawnr_k.ran, dawnr_k.rejected, dawnr_k.failures, memory_stop, dawnr_k.reset_bytes);
    return dawnr_k.failures != 0;
}
"""
# The processor's block copy: measured about 3 times faster than a loop at -O0 on a 28 KB range, and no compiler instruments or replaces it. Elsewhere a
# loop, volatile so that no optimisation turns it into a call to memcpy.
BLOCK_COPY = '    __asm__ volatile("rep movsb" : "+D"(to), "+S"(from), "+c"(size) : : "memory");\n'
LOOP_COPY = "    while (size-- > 0) {\n        *to++ = *from++;\n    }\n"
RESET_LIMIT = 1 << 20
# Below the 512 MiB of the job that runs the program (native_run.MEMORY), with room for AddressSanitizer's shadow of the heap, one byte for eight.
HEAP_LIMIT_MB = 384
NUMERIC_WORDS = {"int", "long", "short", "float", "double", "_Bool", "__int128", "unsigned", "signed"}
SKIPPED_DIRECTIVE = re.compile(r"(?m)^[ \t]*#[ \t]*(?:include|include_next|line|pragma|error|warning|[0-9]+)\b.*$")
C_TOKEN = re.compile(r"""/\*.*?\*/|//[^\n]*|'(?:\\.|[^'\\\n])*'|("(?:\\.|[^"\\\n])*")""", re.S)
MAX_WORDS, LONGEST_RAW_WORD = 64, 130
ESCAPE = re.compile(r"\\(?:([0-7]{1,3})|x([0-9a-fA-F]+)|u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|(['\"?\\abfnrtv]))")
SIMPLE_ESCAPES = dict(zip("'\"?\\abfnrtv", b"'\"?\\\a\b\f\n\r\t\v"))
SMALL_LENGTH = 8


def string_literals(text: str) -> list[str]:
    """The string literals of C text as they are written, in order of first appearance and without repeats: at most MAX_WORDS of them, and none whose
    spelling is too long to be 32 bytes. A comment, a character constant and an #include name are not strings. `word_bytes`
    decodes one, and drops a word that is too long or has a NUL."""
    found: list[str] = []
    for match in C_TOKEN.finditer(SKIPPED_DIRECTIVE.sub("", text)):
        token = match.group(1)
        if token and token != '""' and len(token) <= LONGEST_RAW_WORD and token not in found:
            found.append(token)
            if len(found) == MAX_WORDS:
                break
    return found


def word_bytes(literal: str) -> bytes | None:
    """What a string literal holds (C11 6.4.4.4 and 6.4.5), if a string input can hold it: 1 to 32 bytes and no NUL."""
    out, body, at = b"", literal[1:-1], 0
    while at < len(body):
        found = ESCAPE.match(body, at) if body[at] == "\\" else None
        if body[at] == "\\" and not found:
            return None
        if not found:
            out += body[at].encode(errors="replace")
            at += 1
            continue
        octal, hexadecimal, short, wide, simple = found.groups()
        point = int(short or wide or "0", 16)
        value = int(octal, 8) if octal else int(hexadecimal, 16) if hexadecimal else 0
        if value > 255 or point > 0x10FFFF or 0xD800 <= point < 0xE000:
            return None
        out += bytes([SIMPLE_ESCAPES[simple]]) if simple else chr(point).encode() if short or wide else bytes([value])
        at = found.end()
    return out if 1 <= len(out) <= 32 and 0 not in out else None


def word_eligible(kind: str) -> bool:
    """An input whose elements may be bytes: by its name, a type of any other kind is out, and the compiler checks the size where the draw is made."""
    return not (set(kind.split()) & NUMERIC_WORDS) or bool({"char"} & set(kind.split()))


def tied_lengths(case: dict) -> dict[str, str]:
    """Input lengths that the harness sets equal to the length of an input before them, as a draft does for pointers that share a length."""
    order = [item["name"] for item in case["inputs"] if cases.shape_of(item) is not None]
    tied = {}
    for follower, leader in re.findall(r"__CPROVER_assume\(\s*(\w+)_len\s*==\s*(\w+)_len\s*\)", case["harness"]):
        if follower in order and leader in order and order.index(leader) < order.index(follower) and follower not in tied:
            tied[follower] = leader
    return tied


def draw_statement(case: dict, item: dict, index: int) -> str:
    """How one scalar is drawn. A length draws inside its stated range, in tiers, or as the length of the input the harness ties it to; an element of a string
    draws no NUL, and an element past the length is not drawn, since nothing reads it."""
    name, kind = item["name"], item["type"]
    shapes = {source["name"]: cases.shape_of(source) for source in case["inputs"] if cases.shape_of(source) is not None}
    strings = {source["name"] for source in case["inputs"] if "string" in source}
    record, field = f"dawnr_k.values[{index}]", f"dawnr_k.in.{name}"
    indent = "        "
    guard = None
    if name.endswith("_len") and name[:-4] in shapes:
        shape = shapes[name[:-4]]
        leader = tied_lengths(case).get(name[:-4])
        if leader is not None:
            value = f"dawnr_k.values[{[scalar['name'] for scalar in cases.scalars(case)].index(leader + '_len')}]"
        else:
            value = f"dawnr_length({shape.get('min', 0)}, {shape['max']})"
    else:
        value = f"dawnr_draw((int)sizeof({kind}))"
        owner = re.fullmatch(r"(.+)_e([0-9]+)", name)
        if owner and owner.group(1) in shapes:
            if owner.group(1) in strings:
                value = f"dawnr_not_zero((int)sizeof({kind}))"
            if int(owner.group(2)) >= shapes[owner.group(1)].get("min", 0):
                guard = f"dawnr_k.in.{owner.group(1)}_len > {owner.group(2)}"
    statement = f"{record} = {value};\n{indent}memcpy(&{field}, &{record}, sizeof {field});\n"
    if guard is None:
        return indent + statement
    return f"{indent}if ({guard}) {{\n{indent}    " + statement.replace(f"\n{indent}", f"\n{indent}    ") + f"{indent}}}\n"


def word_statement(item: dict, index: int, number: int) -> str:
    """After the draws of one string or array of bytes: in a draw that uses words, replace them by a word with bytes around it."""
    name, kind, shape = item["name"], item["type"], cases.shape_of(item)
    if shape["max"] == 0:
        return ""
    targets = ", ".join(f"&dawnr_k.in.{name}_e{element}" for element in range(shape["max"]))
    return (f"        if (dawnr_k.profile == 4 && sizeof({kind}) == 1) {{\n            static void *const dawnr_targets{number}[] = {{{targets}}};\n"
            f"            dawnr_fill_word(&dawnr_k.values[{index}], &dawnr_k.values[{index + 1}], {shape.get('min', 0)}, {shape['max']}, {1 if 'string' in item else 0});\n"
            f"            memcpy(&dawnr_k.in.{name}_len, &dawnr_k.values[{index}], sizeof dawnr_k.in.{name}_len);\n"
            f"            for (unsigned long long element = 0; element < dawnr_k.values[{index}]; ++element) {{\n"
            f"                memcpy(dawnr_targets{number}[element], &dawnr_k.values[{index + 1} + element], sizeof({kind}));\n            }}\n        }}\n")


# For a case that links files: the stub of a function with no body calls this, which ends the draw as a rejection does, and counts it.
# The counters live in the sampler's own object, which the write-back of the program's data leaves alone.
NO_BODY = r'''
void dawnr_no_body(const char *name)
{
    if (dawnr_k.no_body_draws++ == 0) {
        dprintf(1, "\n%s native: no body: %s\n", dawnr_mark, name);
    }
    dawnr_k.has_no_body = 1;
    __builtin_longjmp(dawnr_k.jump, 1);
}
'''


def sample_unit(case: dict, parts: dict) -> str:
    """The sampler as text that follows the native preprocessor output of the case's unit."""
    inputs = cases.scalars(case)
    names = ", ".join(json.dumps(item["name"]) for item in inputs)
    arguments = ", ".join(f"dawnr_k.in.{item['name']}" for item in inputs)
    parameters = ", ".join(f"{item['type']} {item['name']}" for item in inputs)
    fields = "".join(f"{item['type']} {item['name']}; " for item in inputs)
    owners, positions, draws, first, number = [], [], "", 0, 0
    literals = string_literals(parts["definitions"] + "\n" + parts["prelude"])   # the function under test first: the table keeps the first MAX_WORDS
    words = list(dict.fromkeys(word for word in map(word_bytes, literals) if word is not None))
    use_words = False
    tied = tied_lengths(case)
    for item in case["inputs"]:
        shape = cases.shape_of(item)
        if shape is None:
            owners.append("-1")
            positions.append("0")
            draws += draw_statement(case, inputs[first], first)
            first += 1
            continue
        owners += ["-1"] + [str(first)] * shape["max"]
        positions += ["0"] + [str(element) for element in range(shape["max"])]
        for index in range(first, first + 1 + shape["max"]):
            draws += draw_statement(case, inputs[index], index)
        if words and word_eligible(item["type"]) and item["name"] not in tied:   # a follower's length is the leader's: a word of another length would break the tie
            use_words = True
            draws += word_statement(item, first, number)
            number += 1
        first += 1 + shape["max"]
    loop = (LOOP.replace("NO_BODY_FIELDS", "    unsigned long long no_body_draws;\n    int has_no_body;\n" if "linked" in case else "").replace("NAMES", names).replace("COUNT", str(len(inputs))).replace("INPUTS", fields).replace("OWNERS", ", ".join(owners)).replace("POSITIONS", ", ".join(positions)))
    linked = "linked" in case
    word_text = "\n".join(f"static const unsigned char dawnr_word_{index}[] = {{{', '.join(map(str, word))}}};" for index, word in enumerate(words))
    table = ", ".join(f"{{dawnr_word_{index}, {len(word)}}}" for index, word in enumerate(words))
    main = (MAIN.replace("PROFILES", "5" if use_words else "4").replace("DRAWS", draws).replace("ARGUMENTS", arguments)
            .replace("REJECTION", "if (dawnr_k.has_no_body) {\n            dawnr_k.has_no_body = 0;\n        } else " if linked else ""))
    if linked:
        main = main.replace('\\"reset_bytes\\": %zu}', '\\"reset_bytes\\": %zu, \\"no_body_draws\\": %llu}').replace("memory_stop, dawnr_k.reset_bytes)", "memory_stop, dawnr_k.reset_bytes, dawnr_k.no_body_draws)")
    x86 = parts["preprocessor"]["target"].startswith(("x86_64", "i386", "i486", "i586", "i686"))
    loop = loop.replace("COPY_BODY", BLOCK_COPY if x86 else LOOP_COPY).replace("RESET_LIMIT", str(RESET_LIMIT))
    body = (f"extern void harness({parts['input_parameters']});\n"
            f"static void dawnr_body({parameters})\n{{\n    harness({', '.join(item['name'] for item in inputs)});\n}}\n")
    support = (cases.EXACT_MALLOC + cases.native_stop_wrappers(parts)
               + "void __CPROVER_assume(_Bool condition) { if (!condition) __builtin_longjmp(dawnr_k.jump, 1); }\n"
               + "void __CPROVER_assert(_Bool condition, const char *name) { if (!condition) dawnr_failure(name); }\n"
               + (NO_BODY if linked else ""))
    return (OPTIONS + cases.NATIVE_TYPES + RUNTIME + cases.MARKER + loop
            + (WORDS.replace("WORD_BYTES", word_text).replace("WORD_TABLE", table) if use_words else "") + support + body + main)


def closing_counts(said: list[str]) -> dict:
    """The counts on the wrapper's last marked line, or nothing when that line is missing or is not what the wrapper writes. The marker keeps
    apart what the code under check prints, `{"UID": 0}` too; a line cut short or written over is no record either, and never an error."""
    try:
        counts = json.loads(said[-1]) if said and said[-1].startswith("{") else {}
    except ValueError:
        return {}
    return counts if all(type(counts.get(key)) is int for key in ("draws", "reached_the_end", "rejected", "failed_assertions")) else {}


def sample(root: Path, variant: str, out: Path, count: int = 1_000_000, seed: int = 1, compiler: str = "gcc", timeout: float = 600,
           checked: Path | None = None, reset: bool = True, memory_limit_mb: int = HEAP_LIMIT_MB) -> dict:
    """Draw `count` inputs and run the harness on each. With `reset`, every draw starts from the data the program had before the first one.
    Drawing stops when the program's heap passes `memory_limit_mb`."""
    case = cases.load(root)
    reason = native_run.unavailable(compiler, case["machine"])
    if reason:
        raise ValueError(reason)
    _, scope, parts = cases.build_unit(case, variant, root, checked)
    out.mkdir(parents=True, exist_ok=False)
    unit = parts["sample"]
    (out / "sample.c").write_text(unit)
    (out / "native.i").write_text(parts["native_unit"])
    # -O0, as in the replay: at -O1 the compiler removes a call whose result is unused, and the undefined behaviour with it.
    identity = native.compiler_identity(compiler, out, timeout)
    options = native_run.compiler_options(case["machine"], identity["target"])
    (out / "sample.i").write_text(parts["native_unit"] + unit)
    flags = [*options, "-std=gnu11", "-O0", "-g", "-w", "-fsanitize=undefined", "-fsanitize=address", "-fno-sanitize-recover=all"]
    report = {"format": FORMAT, "case": case["id"], "variant": variant, "unit_sha256": scope["unit_sha256"], "source_sha256": native.digest(unit),
              "candidate_sha256": scope["candidate_sha256"], "count": count, "seed": seed, "reset": reset,
              "native_preprocessed_sha256": native.digest(parts["native_unit"]), "compiler": identity,
              "jobs": {"prepare": parts.get("jobs", {}).get("prepare")}}
    build, compile_arguments, linking = cases.compile_native(parts, compiler, flags, "sample", out, timeout)
    report.update(linking)
    report["jobs"]["compile"] = native.process_record(build, compile_arguments)
    (out / "compile.stderr").write_text(build["stderr"])
    if build["state"] != "finished" or build["exit"] != 0:
        report.update(status="not_compiled", reason=build["stderr"][:600])
    else:
        marker = cases.new_marker()
        arguments = [str(count), str(seed), str(memory_limit_mb), "1" if reset else "0", marker]
        run = native_run.run(out / "sample", arguments, timeout, machine=case["machine"], compiler=compiler)
        report["jobs"]["execute"] = native.process_record(run, arguments)
        for stream in ("stdout", "stderr"):
            (out / f"sample.{stream}").write_text(run[stream])
        report.update(seconds=run["seconds"], exit=run["exit"])
        if run["state"] != "finished":
            report.update(status=run["state"], reason=run["stderr"][:600])
        else:
            said = cases.marked_lines(run["stdout"], marker)
            counts = closing_counts(said)
            report.update(counts)
            report["memory_stop"] = bool(counts.get("memory_stop"))   # False too when a sanitizer ended the run before its closing line
            prefix = "native-sample: assertion failed: "
            report["failed_properties"] = sorted({line[len(prefix):] for line in said if line.startswith(prefix)})
            report["first_inputs"] = [found.group(1) for line in said
                                      if (found := re.match(r"native-sample: (?:input|died on|stopped on) draw (.*)", line))][:5]
            written_back = next((int(found.group(1)) for line in said if (found := re.fullmatch(r"native-sample: reset_bytes (\d+)", line))), None)
            if written_back is not None:
                report.setdefault("reset_bytes", written_back)   # the closing line is not printed when a sanitizer ends the run
            sanitizer = re.search(r"(?m)^.*(runtime error: .*|ERROR: (?:AddressSanitizer|LeakSanitizer): .*)$", run["stderr"])
            if sanitizer:
                report.update(status="sanitizer_report", report=sanitizer.group(1)[:300], access=native.memory_access(run["stderr"]))
            elif report["failed_properties"] or counts.get("failed_assertions"):
                report.update(status="failed_assertions")
            elif not counts or run["exit"] != 0:
                report.update(status="stopped_early", reason="the program ended before its last line, with a failing status, or with a last line that cannot be read")
            elif counts.get("no_body_draws"):
                # Some draw reached a function that no file of the project defines. Nothing else failed, and what the rest ran is in the counts.
                report.update(status="reached_no_body",
                              no_body=next((line[len(cases.NO_BODY_LINE):] for line in said if line.startswith(cases.NO_BODY_LINE)), None))
            elif counts["reached_the_end"] == 0:
                report.update(status="nothing_reached_the_end")
            else:
                report.update(status="no_failure")
    (out / "sample.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return report


def against_complete(report: dict, allowed_stops=()) -> str | None:
    """How a run of the sampler contradicts a `complete` receipt of the same unit, or None when it does not.

    `complete` says that every execution within the assumptions meets the checked properties, returns within the bound and passes the end of the
    harness. So a failed assertion, a sanitizer report, a run that does not end and a program that ends inside a draw each say otherwise; one of the
    two tools is wrong about the unit, and neither word is a verdict. A machine too slow for the draws also reads as a run that does not end: the
    cost is a verdict not given. Everything else is a unit that was not sampled, which says nothing against the receipt: it did not compile,
    the job failed, memory or output ran out (CBMC bounds neither, and draws add up), no draw reached the end, a stub was reached, or the
    closing line is missing though the program ended with status 0. A stop the case allows ends an execution for CBMC too."""
    status, execute = report.get("status"), (report.get("jobs") or {}).get("execute") or {}
    if status == "failed_assertions":
        return "an assertion CBMC proved fails natively: " + ", ".join(report.get("failed_properties") or ["unnamed"])
    if status == "sanitizer_report":
        said = report.get("report") or "a sanitizer report"
        aborts = "AddressSanitizer: ABRT" in said and {"abort", "__builtin_abort"} & set(allowed_stops)
        return None if aborts else f"CBMC found no failure, and natively there is one: {said}"
    if status == "timeout" or (status == "resource_limit" and execute.get("limit_exhausted") == "cpu_time"):
        return "CBMC says every execution returns within the bound, and the native run did not end in its time"
    if status == "stopped_early" and not allowed_stops and (report.get("first_inputs") or report.get("exit")):
        return f"CBMC says every execution reaches the end, and the native program ended before it with status {report.get('exit')}"
    return None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("case", type=Path, help="directory holding case.json and its pinned source files")
    parser.add_argument("--variant", choices=("original", "fixed"), default="fixed")
    parser.add_argument("--count", type=int, default=1_000_000)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--keep-state", action="store_true", help="do not write the program's data back before each draw: a static changed by one draw stays changed in the next, as in the first version")
    parser.add_argument("--compiler", default="gcc")
    parser.add_argument("--checked", type=Path, help="use the frozen candidate from this gate output directory")
    parser.add_argument("--timeout", type=float, default=600)
    parser.add_argument("--out", type=Path, required=True, help="new artifact directory; existing directories are refused")
    args = parser.parse_args(argv)
    try:
        report = sample(args.case, args.variant, args.out, args.count, args.seed, args.compiler, args.timeout, args.checked, not args.keep_state)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"status": "input_error", "reason": str(error)}))
        return 2
    print(json.dumps({key: report.get(key) for key in ("case", "variant", "status", "draws", "reached_the_end", "rejected", "failed_assertions", "failed_properties", "seconds", "reset_bytes", "memory_stop", "report", "reason")}))
    return 0 if report["status"] == "no_failure" else 1


if __name__ == "__main__":
    sys.exit(main())
