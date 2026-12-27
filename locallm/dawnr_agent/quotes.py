"""dawnr_agent/quotes.py: find the quotes in an answer that are in nothing the session read.

An answer can quote a file from memory instead of from what was read, and still set the quote in a code block or a
blockquote, where it looks like the file's own text: a condition with a clause missing, two lines run into one, an
error message in other words. This module takes the quoted material in a final answer (Markdown), looks for each piece
in the texts the session read (its tool results: fs_read windows, fs_search hits, patches) and returns what is in none
of them, so that the person can be told. test_dawnr_quotes.py has the motivating case: a patch tests `hit.mFraction`
and `HasContactInCurrentStep` over two lines, and the answer's code block showed an `if` on `HasContactInCurrentStep`
alone.

What counts as a quote:
  - every line of a fenced code block (``` or ~~~, with a language or without);
  - every blockquote line, without its ">";
  - every passage of six words or more in double quotes, straight or curly (U+201C, U+201D), on a line of prose.

When a quote counts as found. Whitespace never counts: on both sides each run of it is one space, with none at the ends.
  - A quote is found when it is inside one line of a source, as that line was read.
  - A blockquote line or a quoted passage can run across the source's line breaks, so it is also found inside the
    source's whole text: its lines joined by spaces, each line first taken without a program's line prefix and then
    without a patch's one-character "+", "-" or " ". A quote of a patch's lines without their markers is found this
    way. A patch is joined once more as each of its two texts, without its "-" lines and without its "+" lines.
  - A line prefix is fs_read's or cat -n's number and tab, grep -n's `N:` or `path:N:`. It is taken off only where
    every line of a run has one and the numbers count up; a run is cut where a number is not the one after the last.
  - The lines of one file are joined the same way wherever the tools showed them: in two fs_read windows, as two
    fs_search hits, or as one of each. Each line is taken without what the tool put on or around it (a hit's file name
    and number, a window's header and hints, a document's page marks), and only lines the file has one after the other,
    in one version of it, are joined: two windows whose sha256 differ, or between which an edit of the file ran (a
    Changed among the sources, in the order of the calls), are not.
  - A blockquote line or a passage is also found without Markdown's inline formatting on either side: a backslash
    before punctuation, a code span's backticks, and the emphasis CommonMark pairs (a lone * or _ is the text's own).
    A reader does not see these. A code line keeps every character.
  - A quote with an ellipsis ("...", the character, either in brackets) that is not found as written is found when
    its pieces are in one source in order, each piece being one that has something to check.
  - A code block that is a diff (its language is diff, patch or udiff, or a line of it starts with a hunk header
    `@@ -a,b +c,d @@`, whatever its tag) is compared as what it quotes: each line without its "-", "+" or " ", a hunk
    header by its heading, a line that names the files not at all. A line is reported as the answer has it.

Never reported: a quote with nothing in it to check (no letter or digit, as in punctuation, brackets or an ellipsis,
or fewer than four characters that are not spaces), a fence inside a blockquote, a passage of fewer than six words.

This is the test locallm/rag_quote.py makes of a quote (word for word in a document, whitespace folded), made of free
Markdown instead of a quoting syntax. Found means copied, not right: a line copied exactly from the old side of a
patch is found as surely as one from the new. Text in, text out (None for a text is no text: no quotes, nothing
read); standard library only.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable, NamedTuple

FENCE = re.compile(r"\s*(`{3,}|~{3,})(.*)")          # a code fence, and the rest of its line
MARKERS = re.compile(r"\s*(?:>\s?)+")                # a blockquote line's ">", nested ones too
NUMBER = re.compile(r" *(\d{1,15})\t")                   # fs_read's line number, right-aligned, and its tab
QUOTED = re.compile(r'"([^"]*)"|\u201c([^\u201c\u201d]*)\u201d')
WORDS = 6                                           # a passage in quotes of fewer words is a phrase
# Folded when comparing, never shown: a comment's marker at the start of a line (where a comment runs on), a Markdown
# link (a reader quotes it by its text) and quote marks of every style, escaped ones included, which count as one.
# A copy that differs from its source only in these is still a copy.
COMMENT = re.compile(r"\s*(?:/\*+|\*+/?|//+|#+|--|;+)\s?")
# What was read is untrusted text, up to 64,000 characters a reply, so LINK must never backtrack. A link's text
# holds no bracket and its address no parenthesis except balanced pairs, three levels deep (CommonMark 6.3: an
# address holds balanced pairs, and an implementation should support three levels). Each character is then matched
# from one place only: the two ways to go on, a character that is no parenthesis and a pair of them, start with
# different characters. If either could run on into the other, a file of brackets would take seconds per read.
_PAIRS = r"\([^()\n]*\)"
for _level in range(2):
    _PAIRS = r"\((?:[^()\n]|" + _PAIRS + r")*\)"
LINK = re.compile(r"\[([^\[\]\n]*)\]\((?:[^()\n]|" + _PAIRS + r")*\)")
QUOTE_MARKS = str.maketrans(dict.fromkeys("'\u2018\u2019\u201a\u201b\u2032\u201c\u201d\u201e\u201f\u2033", '"'))
# What the tools show of a file's lines, and around them (dawnr_agent/files.py): an fs_read window's header (the file,
# its first and last line, and the file's sha256 when it was read whole), the same for a document's text, whose
# pages are marked on lines of their own; a search's header, then each hit after its file's name and its number; and
# a reply cut at its size. Lines a file has one after the other are one text however the tools showed them: in two
# windows of one version of it, as two hits, a window and a hit.
WINDOW = re.compile(r"(.*): lines (\d{1,15})-(\d{1,15}) of \d+, \d+ bytes(?:, sha256 ([0-9a-f]+))?")
# the reader's name for what it read ("pdf, 2 pages", "text (cp1252)": doc_read.read) holds brackets one deep at most
DOCUMENT = re.compile(r"(.*) \(((?:[^()]|\([^()]*\))*)\): lines (\d{1,15})-(\d{1,15}) of \d+ of its text, \d+ bytes$")
PAGE = re.compile(r"\[page \d+\]$")
SEARCH = re.compile(r"search for .* \(literal, .*\): \d+ matches in \d+ files, \d+ files searched$")
HIT = re.compile(r"(.+?):(\d{1,15}): (.*)")
CLIPPED = re.compile(r"\[truncated at \d+ characters\]$")
# A unified diff (POSIX diff, "Diff -u or -U Output Format",
# pubs.opengroup.org/onlinepubs/9799919799/utilities/diff.html; git-scm.com/docs/git-diff, "Generating patch text
# with -p") is two texts, the old one's lines marked "-", the new one's "+", the lines of both " ", and its own
# syntax: each hunk's header with the lines it covers, "@@ -12,2 +12,2 @@", which git follows with the name of the
# function the hunk is in; and the lines that name the files ("---", "+++", and git's "diff --git" and extended
# headers). In what was read, a patch is a text with a hunk header, or a file named .patch or .diff; in an answer, a
# code block whose language is diff, patch or udiff.
HUNK = re.compile(r"@@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @@")
HUNK_HEAD = re.compile(r"@@ .*?@@ ?")                # an answer's, whose numbers may be anything
DIFF_FILES = re.compile(r"diff --git |index [0-9a-f]+\.\.[0-9a-f]+|(?:---|\+\+\+) \S+(?:$|\t)|(?:old|new) mode "
                        r"|(?:new|deleted) file mode |(?:dis)?similarity index |rename (?:from|to) |copy (?:from|to) "
                        r"|Binary files |\\ No newline at end of file")
DIFF_TAGS = ("diff", "patch", "udiff")
# Markdown's inline formatting, which a reader of the text does not see (CommonMark 0.31.2, spec.commonmark.org/0.31.2:
# 2.4 Backslash escapes, 6.1 Code spans, 6.2 Emphasis and strong emphasis): a quote in prose is also compared without
# a backslash before punctuation, without backticks, and without the * and _ of emphasis, on both sides (not an _
# inside a word, as in snake_case). A code line is compared with every one of them: there they are the code.
ESCAPED = re.compile(r"\\([!-/:-@\[-`{-~])")
BACKTICKS = re.compile(r"`+")
# An ellipsis in a quote, bare or in brackets, stands for words the answer leaves out
ELLIPSIS = re.compile(r"\[\s*(?:\.{3,}|\u2026)\s*\]|\.{3,}|\u2026")


class Changed(NamedTuple):
    """A marker among the sources, in the order the task made its calls, that a change ran.
    `path` is the file an edit or a write changed, or None for an undo, a shell command or a run command, which may
    have changed any file and does not say which. Windows of a file read on either side of a marker that names it
    are windows of two versions, so their line numbers do not join them. A window whose header has no sha256 (a
    file too big to hash) says nothing of its version except when it was read, so this marker is what parts it.
    """
    path: str | None


def unfound_quotes(answer: str | None, sources: Iterable[str | Changed | None] | None) -> list[str]:
    """The quoted material in the answer that is in none of the sources, whitespace made single spaces, in the
    order the answer has it, each once. The sources are texts, in the order they were read, and the changes made
    between them (Changed). None for a text is no text: no answer has no quotes, and a source that is None, or no
    sources, is nothing read."""
    if not answer:
        return []
    texts = [text for text in sources or () if text is not None]
    read = ([_source(text) for text in texts if isinstance(text, str)]
            + [("", _joined(run, patch)) for run, patch in _runs(texts)])
    unmarked: dict[bool, list] = {}                 # what was read without Markdown's inline formatting, when needed
    unfound: list[str] = []
    for quote, compared, spans in _quoted(answer):
        quote, compared = _plain(quote), _plain(compared)
        if quote in unfound or not _checkable(compared):
            continue
        key = _fold(compared)
        if spans:                                   # prose: the quote marks around it and its closing stop are its own
            key = _bare(key)
        if _found(key, spans, read):
            continue
        if spans and any(_found(_bare(_unmarked(key, emphasis)), spans, _without(unmarked, read, emphasis))
                         for emphasis in (True, False)):
            continue
        unfound.append(quote)
    return unfound


def _found(key: str, spans: bool, read: list[tuple[str, tuple[str, ...]]]) -> bool:
    """Whether the key is inside a line of what was read, or, for a quote that may run across line breaks, inside a
    text joined from its lines. A key with an ellipsis, which was not found as it stands (the source may have the
    dots), is found when its pieces are inside one source in the order the key has them (_in_order), a piece with
    nothing to check in it left out; one with no piece to check is nothing to report."""
    if any(key in lines or (spans and any(key in whole for whole in wholes)) for lines, wholes in read):
        return True
    if not ELLIPSIS.search(key):
        return False
    pieces = [piece for piece in (part.strip(" ") for part in ELLIPSIS.split(key)) if _checkable(piece)]
    if not pieces:
        return True
    return any(_in_order(pieces, line) for lines, _wholes in read for line in lines.split("\n")) or (
        spans and any(_in_order(pieces, whole) for _lines_, wholes in read for whole in wholes))


def _in_order(pieces: list[str], text: str) -> bool:
    """Whether each piece is inside the text, each after the end of the one before it."""
    at = 0
    for piece in pieces:
        at = text.find(piece, at)
        if at < 0:
            return False
        at += len(piece)
    return True


def _bare(key: str) -> str:
    return key.strip('" ').rstrip(".,;:!?").strip('" ')


def _without(cache: dict[bool, list], read: list, emphasis: bool) -> list:
    """What was read without Markdown's inline formatting (_unmarked), made once for each of the two ways."""
    if emphasis not in cache:
        cache[emphasis] = [("\n".join(_unmarked(line, emphasis) for line in lines.split("\n")),
                            tuple(dict.fromkeys(_unmarked(whole, emphasis) for whole in dict.fromkeys(wholes))))
                           for lines, wholes in read]
    return cache[emphasis]


def _unmarked(text: str, emphasis: bool = True) -> str:
    """The text a reader sees: no backslash before punctuation, no backticks and, with `emphasis`, none of the
    emphasis that pairs (_paired). With emphasis=False every * and _ stays, so a quote of text whose asterisks are
    its own is still found."""
    return _plain(ESCAPED.sub(r"\1", _paired(text) if emphasis else text).replace("`", ""))


class _Run:
    """A run of * or _ that Markdown could read as emphasis: its character, its length, whether it can open and
    whether it can close emphasis, and how many of its characters a match has used."""
    __slots__ = ("char", "length", "opens", "closes", "used", "serial")

    def __init__(self, char: str, length: int, opens: bool, closes: bool):
        self.char, self.length, self.opens, self.closes, self.used, self.serial = char, length, opens, closes, 0, 0


def _punctuation(char: str) -> bool:
    return char in "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~" or unicodedata.category(char)[0] in "PS"


def _paired(text: str) -> str:
    """The text without the * and _ that are emphasis, which a reader does not see: the delimiter runs that
    CommonMark 0.31.2 (spec.commonmark.org/0.31.2, 6.2 Emphasis and strong emphasis) pairs, an opening run and a
    closing one of the same character around text, by its left- and right-flanking rules, its rule of three and its
    process-emphasis steps. A run it does not pair stays (`5 * 3`, `*a`, `snake_case`), as does one inside a code
    span or after a backslash."""
    if "*" not in text and "_" not in text:
        return text
    ticks: dict[int, list[int]] = {}                            # code spans: where each length of backticks runs
    for tick in BACKTICKS.finditer(text):
        ticks.setdefault(len(tick.group()), []).append(tick.start())
    seen: dict[int, int] = {}
    parts: list[str | _Run] = []
    runs: list[_Run] = []
    i, n, literal = 0, len(text), 0
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n and _punctuation(text[i + 1]):
            i += 2
        elif c == "`":
            size = len(BACKTICKS.match(text, i).group())
            # after an escaped backtick the rest of its run is a run of its own, of a length the table may not
            # hold ("\```" leaves two): it opens a span only if a later run of that length closes it
            starts, k = ticks.get(size, []), seen.get(size, 0)
            while k < len(starts) and starts[k] < i + size:     # the next run of this length closes the span
                k += 1
            seen[size] = k
            i = starts[k] + size if k < len(starts) else i + size
        elif c in "*_":
            j = i
            while j < n and text[j] == c:
                j += 1
            before, after = text[i - 1] if i else " ", text[j] if j < n else " "
            left = not after.isspace() and (not _punctuation(after) or before.isspace() or _punctuation(before))
            right = not before.isspace() and (not _punctuation(before) or after.isspace() or _punctuation(after))
            opens = left if c == "*" else left and (not right or _punctuation(before))
            closes = right if c == "*" else right and (not left or _punctuation(after))
            parts.append(text[literal:i])
            run = _Run(c, j - i, opens, closes)
            parts.append(run)
            runs.append(run)
            i = literal = j
        else:
            i += 1
    if not runs:
        return text
    parts.append(text[literal:])
    openers: list[_Run] = []
    bottom: dict[tuple[str, bool, int], int] = {}              # per kind of closer, the openers below it do not match
    for serial, run in enumerate(runs, 1):
        run.serial = serial
        if run.closes:
            key = (run.char, run.opens, run.length % 3)
            while run.length > run.used:
                at = len(openers) - 1
                while at >= 0 and openers[at].serial > bottom.get(key, 0):
                    opener = openers[at]
                    if (opener.char == run.char and opener.opens and opener.length > opener.used
                            and not ((run.opens or opener.closes) and (opener.length + run.length) % 3 == 0
                                     and (opener.length % 3 or run.length % 3))):
                        break
                    at -= 1
                else:
                    at = -1
                if at < 0 or openers[at].serial <= bottom.get(key, 0):
                    bottom[key] = openers[-1].serial if openers else 0
                    break
                opener = openers[at]
                use = 2 if opener.length - opener.used >= 2 and run.length - run.used >= 2 else 1
                opener.used += use
                run.used += use
                del openers[at + 1:]
                if opener.length == opener.used:
                    del openers[at]
        if run.opens and run.length > run.used:
            openers.append(run)
    return "".join(part if isinstance(part, str) else part.char * (part.length - part.used) for part in parts)


def _lines(text: str) -> list[str]:
    """`text`'s lines as the file tools count them (dawnr_agent/files.py, grep -n): split at a line feed only, with
    a carriage return before it part of the line end, and no line after a last line feed. str.splitlines also splits
    at a vertical tab, a form feed, U+2028 and others, which a file's line can hold."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def _quoted(answer: str) -> list[tuple[str, str, bool]]:
    """(text as the answer has it, text as it is compared, whether it may run across a source's line breaks) for
    each piece of quoted material, in order."""
    out: list[tuple[str, str, bool]] = []
    open_fence = ""                                 # the fence of the code block being read; "" outside one
    diff, indent = False, 0                         # whether that block is a diff, and how far its fence is indented
    lines = _lines(answer)
    for at, line in enumerate(lines):
        fenced, marked = FENCE.match(line), MARKERS.match(line)
        if open_fence:
            if (fenced and fenced.group(1)[0] == open_fence[0] and len(fenced.group(1)) >= len(open_fence)
                    and not fenced.group(2).strip()):
                open_fence = ""
            else:
                out.append((line, _diff_line(line, indent) if diff else line, False))
        elif fenced and not (fenced.group(1)[0] == "`" and "`" in fenced.group(2)):   # ```x``` is inline code
            open_fence = fenced.group(1)
            indent = len(line) - len(line.lstrip(" "))
            diff = (fenced.group(2).strip().split(" ")[0].lower() in DIFF_TAGS
                    or _is_diff(lines[at + 1:], fenced, indent))
        elif marked:
            inner = line[marked.end():]
            if not FENCE.match(inner):              # a code block set in a blockquote: its fences are not quotes
                out.append((inner, inner, True))
        else:
            for straight, curly in QUOTED.findall(line):
                passage = straight or curly
                if len(passage.split()) >= WORDS:
                    out.append((passage, passage, True))
    return out


def _is_diff(rest: list[str], fence, indent: int) -> bool:
    """Whether the code block that `fence` opens, whose lines start `rest`, is a diff by what is in it, whatever its
    language tag says (a model leaves the tag off, or names the file's language): a hunk header in it, `@@ -a,b +c,d
    @@`, which no other code starts a line with."""
    open_fence = fence.group(1)
    for line in rest:
        closing = FENCE.match(line)
        if (closing and closing.group(1)[0] == open_fence[0] and len(closing.group(1)) >= len(open_fence)
                and not closing.group(2).strip()):
            return False
        if HUNK.match(line[min(indent, len(line) - len(line.lstrip(" "))):]):
            return True
    return False


def _diff_line(line: str, indent: int) -> str:
    """What a line of a diff block in an answer quotes: a line of either text without its "-", "+" or " "; of a hunk's
    header, its heading; of a line that names files, nothing. The fence's indentation is not the line's
    (CommonMark: spec.commonmark.org/0.31.2/#fenced-code-blocks, up to that many spaces come off each line)."""
    line = line[min(indent, len(line) - len(line.lstrip(" "))):]
    if DIFF_FILES.match(line):
        return ""
    hunk = HUNK_HEAD.match(line)
    if hunk:
        return line[hunk.end():]
    return line[1:] if line[:1] in ("+", "-", " ") else line


def _source(text: str) -> tuple[str, tuple[str, ...]]:
    """A source's lines as they were read, one to a line, and its whole text joined from its lines: each line taken
    without a program's line prefix where the output's lines consistently carry one (_stretches) and a patch's
    marker; whitespace made single spaces in both. A line needs nothing taken off to be searched on its own (what
    is inside the rest of a line is inside the line, and a quote that keeps a prefix or the "+" is found too); the
    prefixes matter where lines are joined, between the end of one and the next. A text with prefixes taken off is
    also joined as it is, for a quote that keeps them."""
    lines = _lines(text)
    stretches = _stretches(lines)
    whole = [joined for stretch in stretches for joined in _joined(stretch, any(map(HUNK.match, stretch)))]
    if len(stretches) != 1 or stretches[0] != lines:
        whole += _joined(lines, any(map(HUNK.match, lines)))
    return "\n".join(_fold(line) for line in lines), tuple(whole)


def _stretches(lines: list[str]) -> list[list[str]]:
    """The lines as stretches of lines one after the other: a run of two lines or more that all carry a program's line
    prefix, with the numbers counting up, is taken without the prefix and cut where a number is not the one after
    the last (grep -n shows the lines that match, which are not one after the other); the lines between such runs
    are a stretch as they are. Prefixes are the output of cat -n and nl (a number and a tab; nl leaves a blank line
    unnumbered), of grep -n on one file (`3:text`, and `3-text` for a context line) and of grep -n on several
    (`path:3:text`). Only where every line of the run has one: a TSV row or a numbered list in a text is its own."""
    out: list[list[str]] = []
    plain: list[str] = []
    i = 0
    while i < len(lines):
        best = max((got for form in (_cat_n, _grep_one, _grep_many) if (got := _follow(lines, i, form))),
                   key=lambda got: got[0], default=None)
        if best is None:
            plain.append(lines[i])
            i += 1
            continue
        if plain:
            out.append(plain)
            plain = []
        i = best[0]
        out += best[1]
    return out + [plain] if plain else out


def _follow(lines: list[str], i: int, form) -> tuple[int, list[list[str]]] | None:
    """(where the run of lines from i that carry this form of prefix ends, its text in stretches), None for a run
    of fewer than two lines."""
    stretches: list[list[str]] = []
    current: list[str] = []
    blanks: list[str] = []
    key = last = None
    end = i
    count = 0
    for j in range(i, len(lines)):
        got = form(lines[j])
        if got is _BLANK and last is not None:
            blanks.append("")
            continue
        if not isinstance(got, tuple) or (last is not None and (got[0] != key or got[1] <= last)):
            break
        key, number, rest = got
        if last is not None and number != last + 1 and current:
            stretches.append(current)
            current, blanks = [], []
        current += blanks + [rest]
        blanks = []
        last, end, count = number, j + 1, count + 1
    if count < 2:
        return None
    return end, stretches + [current]


_BLANK = object()
_GREP_ONE = re.compile(r"(\d{1,15})[:-]")
_GREP_MANY = re.compile(r"(.{1,300}?)[:-](\d{1,15})[:-]")


def _cat_n(line: str):
    """(key, number, text) of a line of cat -n or nl output; _BLANK for the blank line nl leaves unnumbered."""
    number = NUMBER.match(line)
    if number:
        return "", int(number.group(1)), line[number.end():]
    return _BLANK if not line.strip() else None


def _grep_one(line: str):
    number = _GREP_ONE.match(line)
    return ("", int(number.group(1)), line[number.end():]) if number else None


def _grep_many(line: str):
    hit = _GREP_MANY.match(line)
    return (hit.group(1), int(hit.group(2)), line[hit.end():]) if hit else None


def _joined(lines: list[str], patch: bool = False) -> tuple[str, ...]:
    """Lines as one text, each without a patch's one-character marker, and once more each also without a comment's
    marker, where a comment runs on; whitespace made single spaces. Of a patch, the same of each of its two texts
    too: without its "-" lines (the new one), and without its "+" lines (the old one)."""
    texts = [lines] + ([[line for line in lines if line[:1] != "-"], [line for line in lines if line[:1] != "+"]]
                       if patch else [])
    out: list[str] = []
    for text in texts:
        bare = [line[1:] if line[:1] in ("+", "-", " ") else line for line in text]
        uncommented = [line[comment.end():] if (comment := COMMENT.match(line)) else line for line in bare]
        out += [_fold(" ".join(bare)), _fold(" ".join(uncommented))]
    return tuple(out)


def _shown(text: str) -> list[tuple[str, str | None, int, str | None]]:
    """(file, its version, number, text) of each line of a file that this tool's reply shows, without what the tool
    put on it. The version is the sha256 a window's header gives (fs_read gives it for a file it read whole), else
    None, as for a search's hits; a page's mark in a document has None for its text. Nothing for a reply that is
    not a window or a search."""
    lines = _lines(text)
    head = lines[0] if lines else ""
    window, document = WINDOW.match(head), DOCUMENT.match(head)
    if window or document:
        path, start, last = window.group(1, 2, 3) if window else document.group(1, 3, 4)
        version = window.group(4) if window else None
        start, last, body = int(start), int(last), lines[1:]
        if window and body and re.match(rf" *{start}\t", body[0]):        # numbered: each line says which it is
            return [(path, version, int(number.group(1)), line[number.end():]) for line in body
                    if (number := NUMBER.match(line)) and start <= int(number.group(1)) <= last]
        return [(path, version, n, None if document and PAGE.match(line) else line)
                for n, line in enumerate(body[:last - start + 1], start) if not CLIPPED.match(line)]
    if SEARCH.match(head):
        return [(hit.group(1), None, int(hit.group(2)), hit.group(3)) for hit in map(HIT.match, lines[1:]) if hit]
    return []


def _named(changed: str | None, path: str) -> bool:
    """Whether a change to `changed` (as a call named it; None: any file) is a change to the file a header calls
    `path`: the same path, or one that ends with the other after a slash (a header says root and path)."""
    if changed is None:
        return True
    a, b = changed.removeprefix("./").strip("/"), path.removeprefix("./").strip("/")
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def _runs(texts: list) -> list[tuple[list[str], bool]]:
    """The lines the tools showed of each file, in runs of lines the file has one after the other, wherever each was
    shown (two windows, two hits, a window and a hit); of a line shown twice, the longer (a hit's is stripped, and
    cut at 200 characters). A page's mark keeps the lines on either side of it one after the other. Windows of two
    versions of a file (read before and after an edit, which can move its lines) are not joined; a line of no known
    version (a hit) is joined to every version of its file, and to the other such lines. A change to the file that
    ran between two replies (Changed, among the texts in the order of the calls) makes the replies after it of
    another version, whether or not their headers have a sha256 to say so. With each run, whether it is a patch's
    (the file is named .patch or .diff, or the run has a hunk header)."""
    files: dict[tuple[str, str | None, int], dict[int, str | None]] = {}
    changes: list[str | None] = []
    for text in texts:
        if isinstance(text, Changed):
            changes.append(text.path)
            continue
        for path, version, n, line in _shown(text):
            era = sum(_named(changed, path) for changed in changes)         # how many changes to this file so far
            got = files.setdefault((path, version, era), {})
            if n not in got or len(line or "") > len(got[n] or ""):
                got[n] = line
    for (path, version, era), got in files.items():
        for n, line in (files.get((path, None, era), {}) if version is not None else {}).items():
            if n not in got or len(line or "") > len(got[n] or ""):
                got[n] = line
    runs: list[tuple[list[str], bool]] = []
    for (path, _version, _era), got in files.items():
        last = None
        for n in sorted(got):
            if n - 1 != last:
                runs.append(([], path.lower().endswith((".patch", ".diff"))))
            if got[n] is not None:
                runs[-1][0].append(got[n])
            last = n
    return [(run, patch or any(map(HUNK.match, run))) for run, patch in runs]


def _plain(text: str) -> str:
    return " ".join(text.split())


def _fold(text: str) -> str:
    """Text as it is compared: whitespace single spaces, a Markdown link its text, every quote mark one."""
    return _plain(LINK.sub(r"\1", text.replace('\\"', '"').replace("\\'", "'")).translate(QUOTE_MARKS))


def _checkable(quote: str) -> bool:
    """Whether a quote has something in it to check: a letter or a digit, and four characters that are not spaces."""
    return len(quote) - quote.count(" ") >= 4 and any(c.isalnum() for c in quote)
