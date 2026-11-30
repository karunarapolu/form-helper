"""Turns the selector strings in selectors/*.json into Playwright locators (parsed with ast, never eval)."""
import ast
import json
import os
import re

BASE = os.path.dirname(os.path.abspath(__file__))
HEAD = re.compile(r"(?:^|\.)(?:locator|get_by_\w+|filter|first|last|nth)\(")
CALL = re.compile(r"\.?(\w+)\(")


class NotFound(Exception):
    """No selector matched, or a dropdown had no matching option."""


def flatten(node, path=()):
    """{"B": {"fields": {"surname": {...}}, "navigation": {"next": "..."}}} -> ("B.surname", [specs]), ("B.next", [spec])"""
    if isinstance(node, str):
        yield ".".join(path), [node]
    elif isinstance(node, dict) and "primary" in node:
        yield ".".join(path), [node["primary"], *node.get("alternatives", [])]
    elif isinstance(node, dict):
        for key, value in node.items():
            if key != "title" and not key.startswith("_"):
                yield from flatten(value, path if key in ("fields", "navigation") else (*path, key))


def load(name):
    """-> ({"B.surname": [specs]}, {"B": "Personal Details"}) for selectors/<name>."""
    with open(os.path.join(BASE, "selectors", name), encoding="utf-8") as fh:
        data = json.load(fh)
    return dict(flatten(data)), {k: v["title"] for k, v in data.items() if isinstance(v, dict) and "title" in v}


def parse(sel):
    """'locator(".box").filter({ hasText: "x" }).first()' -> [(method, args, kwargs), ...]; a leading CSS selector becomes locator(css)."""
    sel = re.sub(r"\{\s*hasText:", "{'has_text':", sel)
    found = HEAD.search(sel)
    head, chain = (sel[:found.start()], sel[found.start():]) if found else (sel, "")
    steps = [("locator", [head], {})] if head else []
    i = 0
    while i < len(chain):
        call = CALL.match(chain, i)
        j, depth, quote = call.end(), 1, None
        while depth:  # find the matching bracket, ignoring brackets inside quotes
            c = chain[j]
            if quote:
                if c == "\\":
                    j += 1
                elif c == quote:
                    quote = None
            elif c in "'\"":
                quote = c
            elif c in "()":
                depth += 1 if c == "(" else -1
            j += 1
        node = ast.parse(f"f({chain[call.end():j - 1]})", mode="eval").body
        args = [ast.literal_eval(a) for a in node.args]
        kwargs = {k.arg: ast.literal_eval(k.value) for k in node.keywords}
        if args and isinstance(args[0], dict):
            kwargs.update(args.pop(0))
        steps.append((call.group(1), args, kwargs))
        i = j
    return steps


def build(page, sel):
    node = page
    for method, args, kwargs in parse(sel):
        node = getattr(node, method)
        node = node(*args, **kwargs) if callable(node) else node  # .first / .last are properties
    return node


def find(page, specs, wait=8000):
    """First locator (primary, then alternatives) that matches something; polls for `wait` ms."""
    for _ in range(max(1, wait // 250)):
        for spec in specs:
            loc = build(page, spec)
            if loc.count():
                return loc.first
        page.wait_for_timeout(250)
    raise NotFound(specs[0])


def choose(loc, text, tries=12):
    """Select by value or visible text (exact, then contains). Retries because dependent dropdowns load late."""
    want = str(text).strip().casefold()
    for _ in range(tries):
        options = loc.evaluate("s => [...s.options].map(o => [o.value, o.text.trim()])")
        for test in (lambda v, t: want in (v.casefold(), t.casefold()), lambda v, t: want in t.casefold()):
            for value, label in options:
                if value and test(value, label):
                    return loc.select_option(value=value)
        loc.page.wait_for_timeout(500)
    raise NotFound("option")


def tap(loc):
    """Check radios/checkboxes (idempotent), click everything else."""
    if loc.evaluate("e => ['checkbox', 'radio'].includes(e.type)"):
        loc.check(force=True)
    else:
        loc.click()


def put(loc, value):
    """Fill whatever the element is: dropdown, file input (value = {name, mimeType, buffer}), checkable or text."""
    kind = loc.evaluate("e => e.tagName + ':' + (e.type || '')")
    if kind.startswith("SELECT"):
        choose(loc, value)
    elif kind.endswith(":file"):
        loc.set_input_files(value)
    elif kind.endswith((":checkbox", ":radio")):
        tap(loc)
    else:
        loc.fill(value)
