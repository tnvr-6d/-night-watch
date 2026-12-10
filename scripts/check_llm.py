"""Check the API key and model: reads some rule texts and compares them with their known meaning.

Asks for the key without showing it, unless LLM_API_KEY is already set.
"""
import getpass
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [root, os.path.join(root, "tests")]
if not (os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")):
    os.environ["LLM_API_KEY"] = getpass.getpass("API key (hidden): ")
from app import llm  # noqa: E402
from blind import B  # noqa: E402


def simple(c):
    if "fact" in c:
        return (c["fact"], c["op"], None if c["op"] == "is_missing" else c.get("value"))
    if "not" in c:
        return ["not", simple(c["not"])]
    k = "all" if "all" in c else "any"
    kids = []
    for x in map(simple, c[k]):
        kids += x[1:] if isinstance(x, list) and x[0] == k else [x]
    return kids[0] if len(kids) == 1 else [k] + sorted(kids, key=repr)


def tidy(w):
    return [w[0]] + sorted(map(tidy, w[1:]), key=repr) if isinstance(w, list) else w


def one(case):
    text, want, then = case
    t = time.time()
    try:
        r = llm._call(text)
        got = simple(r["when"])
        th = (r["then"]["decision"], r["then"]["reason"], r["then"]["freeze"], r["stop"])
        good = repr(got) == repr(tidy(want)) and th == then
        note = "" if good else f"\n       got  {got} {th}\n       want {tidy(want)} {then}"
    except Exception as e:
        good, note = False, f"\n       {type(e).__name__} {getattr(e, 'code', '')}"
    return good, time.time() - t, text, note


rules = [b for b in B if b[1] is not None][-45:]
with ThreadPoolExecutor(5) as pool:
    res = list(pool.map(one, rules))
for good, dt, text, note in res:
    print("ok  " if good else "FAIL", f"{dt:.1f}s", (text if note else text[:70] + "...") + note)
late = sum(dt > llm.TIMEOUT for _, dt, _, _ in res)
print(f"{llm.MODEL}: {sum(r[0] for r in res)}/{len(res)} correct, slowest {max(r[1] for r in res):.1f}s, {late} over the {llm.TIMEOUT:.0f}s limit")
