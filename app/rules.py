"""Run compiled rules (Rule Language 1.2 - 1.5)."""
import unicodedata

from .features import BUILTINS, FEATURES, KEYWORDS, fact
from .validate import is_int

SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def kind(v):
    return "b" if isinstance(v, bool) else "n" if isinstance(v, (int, float)) else "s" if isinstance(v, str) else "x"


def same(a, b):
    return kind(a) == kind(b) != "x" and a == b


def norm(s):
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", s).lower())


def leaf(op, v, x):
    if op == "is_missing":
        return v is None
    if v is None:
        return False
    if op == "eq":
        return same(v, x)
    if op == "neq":
        return kind(v) == kind(x) and v != x
    if op in ("gt", "gte", "lt", "lte"):
        if not is_int(v) or not is_int(x):
            return False
        return v > x if op == "gt" else v >= x if op == "gte" else v < x if op == "lt" else v <= x
    if not isinstance(x, list):
        return False
    if op == "in":
        return any(same(v, e) for e in x)
    if op == "not_in":
        return not any(same(v, e) for e in x)
    if op == "contains_any":
        return isinstance(v, str) and any(isinstance(e, str) and norm(e) in norm(v) for e in x)
    return False


def holds(c, get):
    if "all" in c:
        return all(holds(x, get) for x in c["all"])
    if "any" in c:
        return any(holds(x, get) for x in c["any"])
    if "not" in c:
        return not holds(c["not"], get)
    return leaf(c["op"], get(c["fact"]), c.get("value"))


def facts_of(c, out):
    if "fact" in c:
        if c["fact"] not in out:
            out.append(c["fact"])
    for x in c.get("all", []) + c.get("any", []) + ([c["not"]] if "not" in c else []):
        facts_of(x, out)
    return out


class Ruleset:
    def __init__(self, default, rules=()):
        """rules: compiled, enabled rules with id and priority."""
        self.default = default
        self.rules = sorted(rules, key=lambda r: (r["priority"], r["id"]))
        names = []
        for r in self.rules:
            facts_of(r["when"], names)
        self.facts = [f for f in names if f in FEATURES or f in BUILTINS]

    def evaluate(self, ev, t, night):
        cache = {}

        def get(name):
            if name not in cache:
                cache[name] = fact(name, ev, t, night) if name in KEYWORDS else None
            return cache[name]
        matched = []
        for r in self.rules:
            if holds(r["when"], get):
                matched.append(r)
                if r["stop"]:
                    break
        facts = {f: get(f) for f in self.facts}
        if not matched:
            return self.default["decision"], [self.default["reason"]], [], False, facts
        # Organizers' clarification: the strictest decision wins, reasons come only from the matched
        # rules with that decision, and NONE is left out when there is another reason.
        decision = max((r["then"]["decision"] for r in matched), key=SEVERITY.get)
        reasons = list(dict.fromkeys(r["then"]["reason"] for r in matched
                                     if r["then"]["decision"] == decision and r["then"]["reason"] != "NONE")) or ["NONE"]
        freeze = any(r["then"]["decision"] == "DECLINE" and r["then"]["freeze"] for r in matched)
        return decision, reasons, [r["id"] for r in matched], freeze, facts
