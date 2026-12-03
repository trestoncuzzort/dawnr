"""Keep partial evaluations lost when an expression lowering substitutes values."""
import re


def partial_operator(e):
    op = e.get("op")
    return (op in ("at", "update", "fill", "slice", "div", "mod", "pow", "isqrt", "sqrt",
                   "index", "partition", "toint", "min_by", "max_by") or
            op in ("min", "max") and len(e["args"]) == 1 or op == "split" and len(e["args"]) == 2)


def partial_values(e, render, partial, path=()):
    """Yield native operations with the guards under which the statement runs them."""
    if partial(e):
        yield e, path
        return
    if "ite" in e:
        c = e["ite"]
        yield from partial_values(c["cond"], render, partial, path)
        for arm, taken in (("then", True), ("else", False)):
            values = list(partial_values(c[arm], render, partial))
            if values:
                branch = path + ((render(c["cond"]), taken),)
                for node, guards in values:
                    yield node, branch + guards
        return
    if any(k in e for k in ("forall", "exists", "comp", "match", "lam")):
        # A binder must stay with its uses, including the range that controls evaluation.
        def has_partial(node):
            if isinstance(node, dict):
                return partial(node, scoped=True) or any(has_partial(v) for v in node.values())
            return isinstance(node, list) and any(has_partial(v) for v in node)
        if has_partial(e):
            yield e, path
        return
    args = [e["field"]["of"]] if "field" in e else e.get("ctor", e.get("call", e)).get("args", [])
    for i, arg in enumerate(args):
        yield from partial_values(arg, render, partial, path)
        if i + 1 < len(args) and e.get("op") in ("and", "or", "implies"):
            path += ((render(arg), e["op"] != "or"),)


class _Word(str):
    pass


class _Group(tuple):
    pass


def groups(text):
    """Keep the spelling of each condition so it can guard a missing evaluation."""
    stack = [(0, [])]
    for m in re.finditer(r"\band then\b|\bor else\b|==>|=>|&&|\|\||\w+|[^\s]", text):
        token = m.group()
        if token == "(":
            stack.append((m.start(), []))
        else:
            start = m.start()
            if token == ")":
                start, children = stack.pop()
                item = _Group(children)
            else:
                item = _Word(token)
            item.source, item.start, item.end = text, start, m.end()
            stack[-1][1].append(item)
    return tuple(stack[0][1])


def _spelling(tokens):
    return tokens[0].source[tokens[0].start:tokens[-1].end]


def _guard(tokens, positive=True):
    while len(tokens) == 1 and isinstance(tokens[0], tuple):
        tokens = tokens[0]
    if len(tokens) == 2 and tokens[0] == "not":
        return _guard(tokens[1:], not positive)
    return positive, tokens


def _known(tokens, facts):
    positive, guard = _guard(tokens)
    for value in (True, False):
        if (value, guard) in facts or guard in ((str(value),), (str(value).lower(),)):
            return positive == value
    for join in ("and then", "or else", "&&", "||"):
        if join in guard:
            i = guard.index(join)
            sides = (_known(guard[:i], facts), _known(guard[i + 1:], facts))
            decides = join in ("or else", "||")
            if decides in sides:
                return positive == decides
            if None not in sides:
                return positive != decides
    return None


def _paths(tokens, wanted, path=()):
    if tokens == wanted:
        yield path
    elif tokens[:1] == ("if",):
        yes, no = tokens.index("then"), tokens.index("else")
        cond = tokens[1:yes]
        yield from _paths(cond, wanted, path)
        for taken, arm in ((True, tokens[yes + 1:no]), (False, tokens[no + 1:])):
            yield from _paths(arm, wanted, path + ((_spelling(cond), taken),))
    elif tokens[:1] == ("let",) and "=" in tokens and "in" in tokens:
        equals, body = tokens.index("="), tokens.index("in")
        yield from _paths(tokens[equals + 1:body], wanted, path)
        # A check inside a binding may only use names available outside it.
        bound = set(re.findall(r"\w+", _spelling(tokens[1:equals]))) - {"_"}
        if bound.isdisjoint(re.findall(r"\w+", _spelling(wanted))):
            for guards in _paths(tokens[body + 1:], wanted, path):
                if all(bound.isdisjoint(re.findall(r"\w+", c)) for c, _ in guards):
                    yield guards
    elif tokens[:1] == ("for",) and "=>" in tokens:
        yield from _paths(tokens[1:tokens.index("=>")], wanted, path)
    elif tokens[:1] == ("case",) and "is" in tokens:
        yield from _paths(tokens[1:tokens.index("is")], wanted, path)
    elif tokens[:1] == ("match",) and "with" in tokens:
        yield from _paths(tokens[1:tokens.index("with")], wanted, path)
    elif tokens[:1] not in (("fun",), ("forall",), ("exists",)):
        for join in ("==>", "or else", "||", "and then", "&&"):
            if join in tokens:
                i = tokens.index(join)
                left = tokens[:i]
                yield from _paths(left, wanted, path)
                guard = (_spelling(left), join not in ("or else", "||"))
                yield from _paths(tokens[i + 1:], wanted, path + (guard,))
                return
        if any(tokens[i:i + len(wanted)] == wanted for i in range(len(tokens))):
            yield path
        else:
            for t in tokens:
                if isinstance(t, tuple):
                    yield from _paths(t, wanted, path)


def missing_paths(text, path, terms):
    """Subtract paths that evaluate the operation from the paths where it is needed."""
    wanted = groups(text)
    paths = [p for term in terms for p in _paths(term, wanted)]
    def remaining(path, facts):
        pending = []
        for p in paths:
            unknown = []
            for cond, taken in p:
                value = _known(groups(cond), facts)
                if value is None:
                    unknown.append(cond)
                elif value != taken:
                    break
            else:
                if not unknown:
                    return
                pending.append(unknown[0])
        if not pending:
            yield path
            return
        cond = pending[0]
        for taken in (True, False):
            yield from remaining(path + ((cond, taken),), facts | {_guard(groups(cond), taken)})

    facts = {_guard(groups(cond), taken) for cond, taken in path}
    if all(_known(guard, facts - {(yes, guard)}) != (not yes) for yes, guard in facts):
        yield from remaining(path, facts)
