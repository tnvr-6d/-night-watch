import asyncio
import copy
import json
import os
import random
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.engine import Engine  # noqa: E402
from app.features import FEATURES, KEYWORDS, fact  # noqa: E402

ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


def ts(minute, sec=0):
    h, m = divmod(22 * 60 + minute, 60)
    return f"2026-12-{10 + h // 24}T{h % 24:02d}:{m:02d}:{sec:02d}+06:00"


def cust(n=1, **k):
    return {"id": f"C-{n}", "segment": "GENERAL", "age_band": "26-35", "account_age_days": 500, "last_active_days": 1,
            "avg_monthly_out": 30000, "home_geo": "Rajshahi", **k}


def ruleset(*rules, default=("APPROVE", "NONE")):
    return {"version": "v", "default": {"decision": default[0], "reason": default[1]},
            "rules": [{"id": i, "priority": p, "enabled": e, "text": t} for i, p, e, t in rules]}


class Client:
    def __init__(self, rules=None, balances=(100000, 50000), cap=5, sid="S", engine=None):
        self.e, self.sid = engine or Engine(), sid
        self.start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0), "config": {
            "night_start": ts(0), "night_end": ts(300), "hold_capacity_per_hour": cap, "gap_timeout_ms": 1500,
            "accounts": [{"account_id": f"A-{i + 1}", "customer_id": f"C-{i + 1}", "balance": b} for i, b in enumerate(balances)],
            "rules": rules or ruleset()}}

    def ev(self, seq, typ, minute=None, **k):
        t = ts(seq if minute is None else minute)
        e = {"session_id": self.sid, "seq": seq, "type": typ, "ts": t, "received_at": t}
        if typ not in ("SESSION_END", "RULES_UPDATE", "ANALYST_VERDICT"):
            e["customer"] = cust(k.pop("c", 1))
        if "amount" in k:
            e["account_id"] = "A-" + e["customer"]["id"][2:]
        e.update(k)
        return e

    def transfer(self, seq, amount, to="X-1", rail="NPSB", minute=None, seen=None, **k):
        return self.ev(seq, "TRANSFER", minute, amount=amount, rail=rail, device_id=k.pop("dev", "D-1"), geo="Dhaka",
                       counterparty={"account_id": to, "bank": "B", "name": "N", "first_seen": seen}, **k)

    async def send(self, ev):
        s, b = await self.e.decide(ev if isinstance(ev, bytes) else json.dumps(ev).encode())
        return s, json.loads(b)


def run(coro):
    return asyncio.run(coro)


HOLD_NEW = ("R1", 1, True, "If the payee is new, hold it for the analysts as mule activity and keep checking the rest.")


def test_order_and_duplicates():
    async def go():
        c = Client()
        assert await c.send(c.start) == (200, ACK)
        evs = [c.transfer(i, 1000 * i) for i in range(2, 12)]
        shuffled = evs[:]
        random.Random(3).shuffle(shuffled)
        res = await asyncio.gather(*(c.send(e) for e in shuffled + shuffled))
        bal, got = 100000, {e["seq"]: r for e, r in zip(shuffled, res)}
        for e in evs:
            ok = bal >= e["amount"]
            bal -= e["amount"] if ok else 0
            assert got[e["seq"]][1]["balance_after"] == bal
        assert res[:10] == res[10:]
        assert await c.send(c.start) == (200, ACK)
        again = await c.send({**evs[0], "received_at": ts(200)})
        assert again == got[2]
        assert await c.send({**evs[0], "amount": 5}) == (409, {"error": "PAYLOAD_MISMATCH"})
    run(go())


def test_lost_event_then_stale():
    async def go():
        c = Client()
        await c.send(c.start)
        t0 = time.monotonic()
        a, b = await asyncio.gather(c.send(c.transfer(3, 10)), c.send(c.transfer(5, 10)))
        dt = time.monotonic() - t0
        assert a[0] == b[0] == 200 and 1.4 < dt < 1.8
        assert await c.send(c.transfer(2, 10)) == (409, {"error": "STALE_SEQ"})
        assert await c.send(c.transfer(4, 10)) == (409, {"error": "STALE_SEQ"})
        t0 = time.monotonic()
        assert (await c.send(c.transfer(6, 10)))[1]["balance_after"] == 99970
        assert time.monotonic() - t0 < 0.1
    run(go())


def test_rush_never_overspends():
    async def go():
        c = Client(balances=(10000,))
        await c.send(c.start)
        res = await asyncio.gather(*(c.send(c.transfer(i, 1000)) for i in reversed(range(2, 32))))
        assert sum(r[1]["decision"] == "APPROVE" for r in res) == 10
        assert [r[1]["decision"] for r in reversed(res)][:10] == ["APPROVE"] * 10
    run(go())


def test_holds_verdicts_and_capacity():
    async def go():
        c = Client(ruleset(HOLD_NEW), cap=2)
        await c.send(c.start)
        s = c.send
        assert (await s(c.transfer(2, 1000, "A-2", "INTERNAL", 2)))[1]["decision"] == "HOLD"
        assert (await s(c.transfer(3, 2000, "X-9", minute=3)))[1]["balance_after"] == 97000
        r = (await s(c.transfer(4, 3000, minute=4)))[1]
        assert (r["decision"], r["reason_codes"], r["matched_rules"], r["balance_after"]) == ("APPROVE", ["HOLD_CAPACITY_EXCEEDED"], ["R1"], 94000)
        assert await s(c.ev(5, "ANALYST_VERDICT", ref_seq=2, verdict="LEGIT")) == (200, ACK)
        assert await s(c.ev(6, "ANALYST_VERDICT", ref_seq=3, verdict="FRAUD")) == (200, ACK)
        assert await s(c.ev(7, "ANALYST_VERDICT", ref_seq=3, verdict="FRAUD")) == (200, ACK)
        assert await s(c.ev(8, "ANALYST_VERDICT", ref_seq=99, verdict="FRAUD")) == (200, ACK)
        r = (await s(c.ev(9, "SALARY_CREDIT", c=2, amount=1, source="x")))[1]
        assert r["balance_after"] == 51001 and r["reason_codes"] == ["NONE"]
        r = (await s(c.ev(10, "REMITTANCE_IN", amount=5, source_country="MY")))[1]
        assert r["balance_after"] == 96005
        assert (await s(c.transfer(11, 10, minute=59)))[1]["decision"] == "APPROVE"     # same hour
        assert (await s(c.transfer(12, 10, minute=60)))[1]["decision"] == "HOLD"        # next hour
        await s(c.ev(13, "RULES_UPDATE", 61, rules=ruleset(("F", 1, True, "If the analysts have confirmed this payee as a fraudster, decline it as mule activity, freeze the account, and don't check any further rules."))))
        assert (await s(c.transfer(14, 10, "X-1", minute=62)))[1]["facts"] == {"counterparty.confirmed_fraud": False}
        r = (await s(c.transfer(15, 10, "X-9", minute=63)))[1]
        assert r["decision"] == "DECLINE" and r["actions"] == [{"type": "FREEZE", "account_id": "A-1"}]
        r = (await s(c.transfer(16, 10, "X-1", minute=64)))[1]
        assert r["reason_codes"] == ["ACCOUNT_FROZEN"] and r["matched_rules"] == [] and r["actions"] == []
        assert (await s(c.ev(17, "SALARY_CREDIT", 65, amount=5, source="x")))[1]["decision"] == "APPROVE"
    run(go())


def test_several_matches_priority_stop_and_default():
    async def go():
        rs = ruleset(("b", 1, True, "If the amount is 10 or more, hold it as card testing and keep checking the rest."),
                     ("a", 1, True, "If the amount is 20 or more, approve it with no fraud reason and keep checking the rest."),
                     ("c", 2, True, "If the amount is 30 or more, decline it as mule activity and don't check any further rules."),
                     ("d", 3, True, "If the amount is 1 or more, decline it as an account takeover and keep checking the rest."),
                     ("e", 0, False, "If the hour in Dhaka is 0 or more, decline it as mule activity and don't check any further rules."),
                     default=("HOLD", "MULE_ACTIVITY"))
        c = Client(rs)
        await c.send(c.start)
        r = (await c.send(c.transfer(2, 35)))[1]
        assert (r["decision"], r["matched_rules"], r["reason_codes"], r["facts"]) == ("DECLINE", ["a", "b", "c"], ["MULE_ACTIVITY"], {})
        hold = [("h1", 1, True, "If the amount is 1 or more, hold it with no fraud reason and keep checking the rest."),
                ("h2", 2, True, "If the amount is 2 or more, hold it as mule activity and keep checking the rest."),
                ("h3", 3, True, "If the amount is 3 or more, hold it as card testing and keep checking the rest."),
                ("h4", 4, True, "If the amount is 4 or more, approve it as an account takeover and keep checking the rest.")]
        for sid, n, want in (("H1", 1, ["NONE"]), ("H2", 9, ["MULE_ACTIVITY", "CARD_TESTING"])):
            h = Client(ruleset(*hold), sid=sid)
            await h.send(h.start)
            r = (await h.send(h.transfer(2, n)))[1]
            assert (r["decision"], r["reason_codes"]) == ("HOLD", want)
        await c.send(c.ev(3, "RULES_UPDATE", rules=ruleset(default=("HOLD", "MULE_ACTIVITY"))))
        r = (await c.send(c.transfer(4, 35)))[1]
        assert (r["decision"], r["matched_rules"], r["reason_codes"]) == ("HOLD", [], ["MULE_ACTIVITY"])
    run(go())


def test_validation():
    async def go():
        c = Client()
        good = c.transfer(2, 10)
        assert await c.send(good) == (400, {"error": "UNKNOWN_SESSION"})
        await c.send(c.start)

        async def err(code, raw=None, **ch):
            e = copy.deepcopy(good)
            for k, v in ch.items():
                o, ks = e, k.split("__")
                for x in ks[:-1]:
                    o = o[x]
                if v is KeyError:
                    del o[ks[-1]]
                else:
                    o[ks[-1]] = v
            assert await c.send(raw if raw is not None else e) == (400, {"error": code}), (code, ch)
        for raw in (b"", b"{", b"[1]", b"null", b'{"a":NaN}', b"\xff"):
            await err("MALFORMED_JSON", raw)
        for k in ("session_id", "seq", "type", "ts", "received_at", "customer", "amount", "rail", "account_id", "geo", "customer__home_geo",
                  "counterparty__first_seen", "counterparty__name"):
            await err("MISSING_FIELD", **{k: KeyError})
            if k != "counterparty__first_seen":
                await err("MISSING_FIELD", **{k: None})
        for k, v in (("amount", 0), ("amount", -5), ("amount", 1.5), ("amount", "10"), ("amount", True), ("rail", "SWIFT"), ("ts", "2026-12-10 22:00:00"),
                     ("ts", "2026-13-10T22:00:00+06:00"), ("ts", "2026-12-10T22:00:00Z"), ("seq", "2"), ("seq", 0), ("customer", []), ("memo", 5),
                     ("customer__segment", "VIP"), ("customer__age_band", "60"), ("counterparty__first_seen", "yesterday"), ("type", 5)):
            await err("INVALID_FIELD", **{k: v})
        await err("UNKNOWN_TYPE", type="REFUND")
        await err("UNKNOWN_ACCOUNT", account_id="A-99")
        await err("UNKNOWN_ACCOUNT", rail="INTERNAL")
        # none of those took the seq, and unknown extra fields are fine
        assert (await c.send({**good, "memo": None, "extra": {"x": 1}}))[1]["balance_after"] == 99990
    run(go())


def test_isolation():
    async def go():
        eng = Engine()
        cs = [Client(sid=f"N{i}", engine=eng, balances=(1000 * (i + 1),)) for i in range(8)]
        await asyncio.gather(*(c.send(c.start) for c in cs))
        res = await asyncio.gather(*(c.send(c.transfer(s, 100)) for s in (3, 2, 4) for c in cs))
        for i, c in enumerate(cs):
            assert (await c.send(c.transfer(5, 1)))[1]["balance_after"] == 1000 * (i + 1) - 301
        assert all(r[0] == 200 for r in res)
    run(go())


def test_features_against_slow_reference():
    """Windows are checked on random nights against a direct reading of the table."""
    rnd = random.Random(5)
    specs = {"f.agents_90m": 90, "f.out_sum_30m_inc": 30, "f.senders_15m": 15, "f.payers_60m": 60, "f.out_count_10m": 10}

    class Night:
        history, balance, fraud_payees = [], {f"A-{i}": 0 for i in range(1, 4)}, set()
    for _ in range(60):
        c, hist, m = Client(), [], 0
        for s in range(2, 40):
            m += rnd.randint(1, 12)
            who = rnd.randint(1, 3)
            e = c.transfer(s, rnd.randint(1, 20000), f"X-{rnd.randint(1, 2)}", minute=m, c=who) if rnd.random() < .6 else \
                c.ev(s, "MFS_CASHOUT", m, c=who, amount=rnd.randint(1, 20000), agent_id=f"G{rnd.randint(1, 4)}", geo="Dhaka")
            t = m * 60
            Night.history = hist
            for name, w in specs.items():
                near = [x for tt, x in hist if t - w * 60 <= tt]
                inc = near + [e]
                tr = e["type"] == "TRANSFER"
                cp = e["counterparty"]["account_id"] if tr else None
                want = {"f.agents_90m": len({x["agent_id"] for x in inc if x["type"] == "MFS_CASHOUT" and x["account_id"] == e["account_id"]}),
                        "f.out_sum_30m_inc": sum(x["amount"] for x in inc if x["account_id"] == e["account_id"]),
                        "f.senders_15m": len({x["account_id"] for x in inc if x["type"] == "TRANSFER" and x["counterparty"]["account_id"] == cp}) if tr else None,
                        "f.payers_60m": len({x["account_id"] for x in near if x["type"] == "TRANSFER" and x["counterparty"]["account_id"] == cp}) if tr else None,
                        "f.out_count_10m": sum(x["account_id"] == e["account_id"] for x in near)}[name]
                assert fact(name, e, t, Night) == want
            hist.append((t, e))


def test_every_table_keyword_exists():
    assert len(KEYWORDS) == 93
    assert {"f.failed_25m", "f.out_cnt_60m", "f.dev_big_60m", "counterparty.is_new", "event.merchant.country"} <= KEYWORDS


def test_night_0():
    async def go():
        night = json.load(open(os.path.join(os.path.dirname(__file__), "Night_Watch_Night_0.json"), encoding="utf-8"))
        eng = Engine()
        ds = {d["event"]["seq"]: d for d in night["deliveries"]}

        async def one(s):
            st, b = await eng.decide(json.dumps(ds[s]["event"]).encode())
            b, want = json.loads(b), dict(ds[s]["body"])
            b.pop("explanation", 0), want.pop("explanation", 0)
            assert (st, b) == (ds[s]["status"], want)
        await one(1); await one(2)
        await asyncio.gather(one(4), one(3))
        for s in (5, 6, 7):
            await one(s)
    run(go())
