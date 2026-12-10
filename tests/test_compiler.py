import itertools
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from app.compiler import compile_text  # noqa: E402
from cases import C, OUT  # noqa: E402


def simple(c):
    if "fact" in c:
        return (c["fact"], c["op"], c["value"])
    if "not" in c:
        return ["not", simple(c["not"])]
    k = "all" if "all" in c else "any"
    out = [k]
    for x in c[k]:
        s = simple(x)
        out += s[1:] if isinstance(s, list) and s[0] == k and len(s) > 1 else [s]
    return out[1] if len(out) == 2 else [k] + sorted(out[1:], key=repr)


def tidy(w):
    """The order inside a group has no meaning."""
    if isinstance(w, list):
        return [w[0]] + sorted((tidy(x) for x in w[1:]), key=repr)
    return w


CASES = [(t, w) for t, w in C if w is not None]


@pytest.mark.parametrize("i", range(len(CASES)))
def test_condition(i):
    text, want = CASES[i][0], tidy(CASES[i][1])
    for frame, (dec, reason, freeze, stop) in OUT:
        full = frame.format(c=text)
        full = full[0].upper() + full[1:]
        r, sure, notes = compile_text(full)
        assert simple(r["when"]) == want and repr(simple(r["when"])) == repr(want), full
        assert (r["then"]["decision"], r["then"]["reason"], r["then"]["freeze"], r["stop"]) == (dec, reason, freeze, stop), full


SINGLE = [(t, w) for t, w in CASES if isinstance(w, tuple)]


def test_combinations():
    """Every leaf text inside every group shape, next to its neighbours."""
    bad = []
    for i, (a, b, c) in enumerate(zip(SINGLE, SINGLE[7:] + SINGLE[:7], SINGLE[19:] + SINGLE[:19])):
        shapes = [
            (f"{a[0]}, and {b[0]}", ["all", a[1], b[1]]),
            (f"{a[0]}, {b[0]}, and {c[0]}", ["all", a[1], b[1], c[1]]),
            (f"{a[0]}, and either {b[0]} or {c[0]}", ["all", a[1], ["any", b[1], c[1]]]),
            (f"either {a[0]}, or both {b[0]} and {c[0]}", ["any", a[1], ["all", b[1], c[1]]]),
            (f"any one of these is true: {a[0]}; {b[0]}; or {c[0]}", ["any", a[1], b[1], c[1]]),
            (f"three things come together: {a[0]}, {b[0]}, and {c[0]}", ["all", a[1], b[1], c[1]]),
            (f"{a[0]} and it is not the case that both {b[0]} and {c[0]}", ["all", a[1], ["not", ["all", b[1], c[1]]]]),
            (f"all of these are true: {a[0]}; it is not the case that {b[0]}; and {c[0]}", ["all", a[1], ["not", b[1]], c[1]]),
        ]
        for j, (text, want) in enumerate(shapes):
            full = OUT[(i + j) % len(OUT)][0].format(c=text)
            got = simple(compile_text(full)[0]["when"])
            if repr(got) != repr(tidy(want)):
                bad.append((full, got))
    for f, g in bad[:40]:
        print("\n", f, "\n  ->", g)
    assert not bad, f"{len(bad)} wrong"


from blind import B  # noqa: E402

BLIND = [b for b in B if b[1] is not None]


@pytest.mark.parametrize("i", range(len(BLIND)))
def test_free_wording(i):
    text, want, then = BLIND[i]
    r, sure, notes = compile_text(text)
    got = simple(r["when"])
    assert repr(got) == repr(tidy(want)), f"{text}\n{notes}"
    assert (r["then"]["decision"], r["then"]["reason"], r["then"]["freeze"], r["stop"]) == then, text
