"""Random nested rules, said with the grouping words of Rule Language 1.7, and the table's own wording."""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_compiler import OUT, SINGLE, compile_text, simple, tidy  # noqa: E402

GOOD = [(t, w) for t, w in SINGLE if len(t) < 150]


def flat(w):
    if isinstance(w, list) and w[0] in ("all", "any"):
        out = [w[0]]
        for x in map(flat, w[1:]):
            out += x[1:] if isinstance(x, list) and x[0] == w[0] else [x]
        kids = list({repr(tidy(x)): x for x in out[1:]}.values())      # saying a condition twice changes nothing
        return kids[0] if len(kids) == 1 else [w[0]] + kids
    return ["not", flat(w[1])] if isinstance(w, list) else w


def say(rnd, depth, top=False):
    if depth == 0 or (not top and rnd.random() < .35):
        return rnd.choice(GOOD)
    if not top and rnd.random() < .2:
        t, w = say(rnd, depth - 1)
        return "it is not the case that " + t, ["not", w]
    kind = rnd.choice(["all", "any"])
    n = rnd.choice([2, 2, 3])
    kids = [say(rnd, depth - 1) for _ in range(n)]
    word = "and" if kind == "all" else "or"
    if n == 2:
        t = ("both " if kind == "all" else "either ") + kids[0][0] + f" {word} " + kids[1][0]
    else:
        t = ("all of these: " if kind == "all" else "any one of these: ") + f"{kids[0][0]}, {kids[1][0]}, {word} {kids[2][0]}"
    return t, [kind] + [k[1] for k in kids]


def rate(depth, n=600):
    rnd, bad = random.Random(depth), []
    for i in range(n):
        t, w = say(rnd, depth, True)
        full = OUT[i % len(OUT)][0].format(c=t)
        got = simple(compile_text(full)[0]["when"])
        if repr(tidy(flat(got))) != repr(tidy(flat(w))):
            bad.append((full, got, w))
    return 1 - len(bad) / n, bad


def test_nested():
    assert rate(1)[0] > .99
    assert rate(2)[0] > .97
    assert rate(3)[0] > .93


K4 = "transfers, MFS cash-outs, card payments or bill payments"
W = "in the {} minutes before this event (both ends of the window included)"
TABLE = {
    "f.agents_90m": "the number of different MFS agents among the MFS cash-outs of the same account " + W.format(90) + ", the current event also counting,",
    "f.bills_20m": "the number of earlier bill payments of the same account " + W.format(20),
    "f.card_30m": "the number of earlier card payments of the same card " + W.format(30),
    "f.card_cnt_5m": "the number of earlier card payments of the same card " + W.format(5),
    "f.card_count_10m": "the number of earlier card payments of the same card " + W.format(10) + ", not counting the current event,",
    "f.card_txn_15m": "how many card payments the same card made " + W.format(15),
    "f.card_max_120m": "the largest amount among the card payments of the same card " + W.format(120) + ", the current event included,",
    "f.card_max_30m": "the largest amount among the earlier card payments of the same card " + W.format(30),
    "f.cash_count_60m": "the number of earlier MFS cash-outs of the same customer " + W.format(60),
    "f.cash_max_45m": "the largest amount among the earlier MFS cash-outs of the same account " + W.format(45),
    "f.cashouts_10m": "the number of earlier MFS cash-outs of the same account " + W.format(10),
    "f.cp_senders_30m": "the number of different accounts among the transfers to the same payee account " + W.format(30) + ", counting the current one,",
    "f.senders_15m": "the number of different sending accounts among transfers to the same payee account " + W.format(15) + ", including the current event,",
    "f.senders_to_cp_60m": "the number of different sender accounts among the transfers to the same payee account " + W.format(60) + ", including the current event,",
    "f.payers_60m": "the number of different sender accounts among the earlier transfers to the same payee account " + W.format(60) + ", without the current event,",
    "f.cust_amt_60m": "the sum of the amounts over the earlier transfers or logins of the same customer " + W.format(60),
    "f.dev_big_60m": "the number of earlier transfers or MFS cash-outs on the same device whose amount is at least 10000 " + W.format(60),
    "f.dev_fail_30m": "the number of earlier logins on the same device that failed " + W.format(30),
    "f.dev_people_60m": "the number of different customers among the earlier logins or transfers on the same device " + W.format(60),
    "f.devices_60m": "the number of different devices among the earlier logins of the same customer " + W.format(60),
    "f.failed_25m": "the number of earlier logins of the same customer that failed " + W.format(25),
    "f.failed_logins_20m": "the number of earlier failed logins of the same customer " + W.format(20),
    "f.mins_since_device_change": "the whole minutes from the customer's latest earlier device change to this event",
    "f.mins_since_fail": "the whole minutes from the customer's latest failed login to this event",
    "f.mins_since_login": "the whole minutes from the customer's latest successful login to this event",
    "f.mins_since_out": f"the whole minutes since the latest earlier outgoing payment (one of {K4}) of the same account",
    "f.mins_since_reset": "the whole minutes from the customer's latest password reset to this event",
    "f.mins_since_sim_swap": "the whole minutes from the customer's latest SIM swap to this event",
    "f.out_cnt_60m": f"the number of earlier outgoing payments ({K4}) of the same account " + W.format(60),
    "f.out_count_25m": f"the number of earlier {K4} of the same account " + W.format(25),
    "f.out_new_sum_90m": "the sum of the amounts of the earlier transfers of the same account to payees never paid before " + W.format(90),
    "f.out_sum_30m_inc": f"the sum of the amounts of the outgoing payments ({K4}) of the same account " + W.format(30) + ", with the current event also counted,",
    "f.out_sum_30m": f"the sum of the amounts of the earlier outgoing payments ({K4}) of the same account " + W.format(30),
    "f.small_card_10m": "the number of earlier card payments of the same card whose amount is at most 100 " + W.format(10),
    "f.tr_max_60m": "the largest amount among the earlier transfers of the same account " + W.format(60),
    "account.balance": "the amount the customer could still spend from the account just before this event",
    "txn.hour": "the hour a clock in Dhaka showed when the event happened",
    "txn.amount_pct_of_monthly_avg": "the amount as a percentage of the customer's average monthly outgoing amount",
    "counterparty.first_seen_days": "the number of days ago, counted on a calendar in Dhaka, that the customer first paid this payee",
    "counterparty.mins_since_beneficiary_add": "the number of full minutes since this customer last added this payee as a beneficiary",
    "event.customer.account_age_days": "the number of days since the customer's account was opened",
    "event.customer.last_active_days": "the number of days since the customer was last active before tonight",
    "event.customer.avg_monthly_out": "the customer's average monthly outgoing amount",
    "event.amount": "the amount",
}


def test_table_wording():
    bad = []
    for f, t in TABLE.items():
        for op, words in (("gte", "is 7 or more"), ("lte", "is no more than 7"), ("eq", "is equal to 7"), ("neq", "is not equal to 7"), ("in", "is one of these: 7, 8"),
                          ("is_missing", "is missing or null")):
            for frame in (OUT[0][0], OUT[1][0]):
                for pre, want in (("", None), ("the customer is elderly, and ", ("event.customer.segment", "eq", "ELDERLY"))):
                    full = frame.format(c=f"{pre}{t} {words}")
                    g = simple(compile_text(full)[0]["when"])
                    leaf = (f, op, {"in": [7, 8], "is_missing": None}.get(op, 7))
                    w = tidy(["all", want, leaf]) if want else leaf
                    if repr(g) != repr(w):
                        bad.append((full, g))
    for b in bad[:25]:
        print(*b, sep="\n  -> ")
    assert not bad, len(bad)
