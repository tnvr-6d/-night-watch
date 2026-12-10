"""Replay a night file against a running service and compare every answer.

python scripts/replay.py http://localhost:8000 path/to/Night_Watch_Night_0.json
"""
import json
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid


def post(base, ev):
    req = urllib.request.Request(base + "/decide", json.dumps(ev).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def main(base, file):
    night = json.load(open(file, encoding="utf-8"))
    sid = "replay-" + uuid.uuid4().hex[:8]        # a fresh night each time
    todo = {d["event"]["seq"]: d for d in night["deliveries"]}
    order = {i: w["order"] for i, w in enumerate(night["waves"])}
    bad = 0

    def check(d, out):
        try:
            out.append((d, post(base, {**d["event"], "session_id": sid})))
        except Exception as e:
            out.append((d, (0, {"no answer": str(e)})))
    done = set()
    for d in night["deliveries"]:
        if d["event"]["seq"] in done:
            continue
        wave = [todo[s] for s in order[d["block"]]] if "block" in d else [d]
        out, threads = [], []
        for w in wave:
            done.add(w["event"]["seq"])
            th = threading.Thread(target=check, args=(w, out))
            th.start(); threads.append(th); time.sleep(0.05)
        for th in threads:
            th.join()
        for w, (status, body) in out:
            want = {k: v for k, v in w["body"].items() if k != "explanation"}
            ok = status == w["status"] and all(body.get(k) == v for k, v in want.items())
            bad += not ok
            print("ok  " if ok else "FAIL", w["event"]["seq"], w["event"]["type"], "" if ok else f"{status} {body}")
    print("all correct" if not bad else f"{bad} wrong")
    return bad


if __name__ == "__main__":
    sys.exit(bool(main(sys.argv[1].rstrip("/"), sys.argv[2])))
