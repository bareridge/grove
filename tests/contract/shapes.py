"""A --json document's shape, and when one breaks another: the userspace
contract's rule for what programs parse (tests/contract/README.md). Plain
Python with no pytest, so CI's gate (.github/scripts/userspace_gate.py)
compares a pinned shape before and after a change with the same rule.

A shape is every field's name and the JSON types it was seen with, nested:
"string", ["null", "string"], {"object": {name: shape}}, {"array": shape}.
A field written "?name" was missing from some of the documents merged into
it: it may be absent. The contract: every pinned field is still there and its
value is one of the pinned types (new fields may be added; none removed or
retyped).
"""
from __future__ import annotations


def shape(v):
    if isinstance(v, bool):
        return "boolean"
    if v is None:
        return "null"
    if isinstance(v, (int, float)):
        return "number"
    if isinstance(v, str):
        return "string"
    if isinstance(v, list):
        items = None
        for x in v:
            items = merge(items, shape(x))
        return "array" if items is None else {"array": items}  # an empty list: an array of anything, as merge writes it
    return {"object": {k: shape(x) for k, x in v.items()}}


def merge(a, b):
    """One shape covering both: types unioned, object fields merged. A field
    missing from one side is optional, written "?<name>": it may be absent,
    and when present it keeps its types."""
    if a is None:
        return b
    if b is None:
        return a
    ta, tb = _types(a), _types(b)
    out: dict = {}
    for t in set(ta) | set(tb):
        if t in ta and t in tb and t == "object":
            out[t] = _merge_fields(ta[t], tb[t])
        elif t in ta and t in tb and t == "array":
            out[t] = merge(ta[t], tb[t])
        else:
            out[t] = ta[t] if t in ta else tb[t]
    return _untypes(out)


def _merge_fields(fa: dict, fb: dict) -> dict:
    def key(fields, name):
        return name if name in fields else ("?" + name if "?" + name in fields else None)
    out = {}
    for name in sorted({k.lstrip("?") for k in fa} | {k.lstrip("?") for k in fb}):
        ka, kb = key(fa, name), key(fb, name)
        if ka and kb:
            s, optional = merge(fa[ka], fb[kb]), ka.startswith("?") or kb.startswith("?")
        else:
            s, optional = (fa[ka] if ka else fb[kb]), True
        out[("?" if optional else "") + name] = s
    return out


def _types(s) -> dict:
    """A shape as {type: detail}: "string" -> {"string": None}, a union list -> its members."""
    if isinstance(s, str):
        return {s: None}
    if isinstance(s, list):
        out = {}
        for x in s:
            out.update(_types(x))
        return out
    return dict(s)


def _untypes(d: dict):
    parts = [t if d[t] is None else {t: d[t]} for t in sorted(d)]
    return parts[0] if len(parts) == 1 else parts


def broken(pinned, now, where: str = "$") -> list[str]:
    """Where now breaks pinned: a field gone (or always there before and now
    sometimes missing), or a value of a type pinned never saw. Empty: nothing
    a program reading pinned's documents relies on has changed."""
    out = []
    tp, tn = _types(pinned), _types(now)
    for t in tn:
        if t not in tp:
            out.append(f"{where}: {t}, pinned as {' or '.join(sorted(tp))}")
    if "object" in tp and "object" in tn:
        fp, fn = tp["object"], tn["object"]
        for k, s in fp.items():
            name = k.lstrip("?")
            kn = name if name in fn else ("?" + name if "?" + name in fn else None)
            if kn is None:
                if not k.startswith("?"):
                    out.append(f"{where}.{name}: gone")
                continue
            if kn.startswith("?") and not k.startswith("?"):
                out.append(f"{where}.{name}: sometimes missing, pinned as always there")
            out += broken(s, fn[kn], f"{where}.{name}")
    if "array" in tp and "array" in tn and tp["array"] is not None and tn["array"] is not None:
        out += broken(tp["array"], tn["array"], f"{where}[]")
    return out
