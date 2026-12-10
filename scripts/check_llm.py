"""Check the API key and model: reads some rule texts and compares them with their known meaning.

Asks for the key without showing it, unless LLM_API_KEY is already set.
"""
import getpass
import os
import sys
import time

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


ok, slow, rules = 0, 0.0, [b for b in B if b[1] is not None][::8]
for text, want, _ in rules:
    t = time.time()
    try:
        got = simple(llm._call(text)["when"])
        good, note = repr(got) == repr(tidy(want)), "" if repr(got) == repr(tidy(want)) else f" got {got}"
    except Exception as e:
        good, note = False, f" {type(e).__name__} {getattr(e, 'code', '')}"
    dt = time.time() - t
    ok, slow = ok + good, max(slow, dt)
    print("ok  " if good else "FAIL", f"{dt:.1f}s", text[:60] + "..." + note)
print(f"{llm.MODEL}: {ok}/{len(rules)} correct, slowest {slow:.1f}s (limit {llm.TIMEOUT:.0f}s)")
