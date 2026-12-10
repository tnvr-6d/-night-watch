"""Facts and features: the keyword table (Rule Language 1.5, 1.6 and 2)."""
from datetime import date

from .validate import MONEY_OUT

T, M, C, B, L = "TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "LOGIN"
OUT = (T, M, C, B)
ACC, CUST, CARD, DEV, PAYEE = "account_id", "customer.id", "card_id", "device_id", "counterparty.account_id"


def path(ev, p):
    for k in p.split("."):
        if not isinstance(ev, dict):
            return None
        ev = ev.get(k)
    return ev


def failed(e):
    return e.get("success") is False


def worked(e):
    return e.get("success") is True


# name: (aggregate, value path, event types, key, window minutes, filter, current event counts)
FEATURES = {
    "f.agents_90m": ("distinct", "agent_id", (M,), ACC, 90, None, True),
    "f.bills_20m": ("count", None, (B,), ACC, 20, None, False),
    "f.card_30m": ("count", None, (C,), CARD, 30, None, False),
    "f.card_cnt_5m": ("count", None, (C,), CARD, 5, None, False),
    "f.card_count_10m": ("count", None, (C,), CARD, 10, None, False),
    "f.card_max_120m": ("max", "amount", (C,), CARD, 120, None, True),
    "f.card_max_30m": ("max", "amount", (C,), CARD, 30, None, False),
    "f.card_txn_15m": ("count", None, (C,), CARD, 15, None, False),
    "f.cash_count_60m": ("count", None, (M,), CUST, 60, None, False),
    "f.cash_max_45m": ("max", "amount", (M,), ACC, 45, None, False),
    "f.cashouts_10m": ("count", None, (M,), ACC, 10, None, False),
    "f.cp_senders_30m": ("distinct", "account_id", (T,), PAYEE, 30, None, True),
    "f.cust_amt_60m": ("sum", "amount", (T, L), CUST, 60, None, False),
    "f.dev_big_60m": ("count", None, (T, M), DEV, 60, lambda e: e["amount"] >= 10000, False),
    "f.dev_fail_30m": ("count", None, (L,), DEV, 30, failed, False),
    "f.dev_people_60m": ("distinct", "customer.id", (L, T), DEV, 60, None, False),
    "f.devices_60m": ("distinct", "device_id", (L,), CUST, 60, None, False),
    "f.failed_25m": ("count", None, (L,), CUST, 25, failed, False),
    "f.last_memo": ("last", "memo", (T,), ACC, None, None, False),
    "f.last_out_memo": ("last", "memo", (T, M), ACC, None, None, False),
    "f.last_reset_method": ("last", "method", ("PASSWORD_RESET",), CUST, None, None, False),
    "f.mins_since_device_change": ("since", None, ("DEVICE_CHANGE",), CUST, None, None, False),
    "f.mins_since_fail": ("since", None, (L,), CUST, None, failed, False),
    "f.mins_since_login": ("since", None, (L,), CUST, None, worked, False),
    "f.mins_since_out": ("since", None, OUT, ACC, None, None, False),
    "f.mins_since_reset": ("since", None, ("PASSWORD_RESET",), CUST, None, None, False),
    "f.mins_since_sim_swap": ("since", None, ("SIM_SWAP",), CUST, None, None, False),
    "f.new_device": ("last", "new_device_id", ("DEVICE_CHANGE",), CUST, None, None, False),
    "f.out_cnt_60m": ("count", None, OUT, ACC, 60, None, False),
    "f.out_new_sum_90m": ("sum", "amount", (T,), ACC, 90, lambda e: e["counterparty"]["first_seen"] is None, False),
    "f.out_sum_30m_inc": ("sum", "amount", OUT, ACC, 30, None, True),
    "f.payers_60m": ("distinct", "account_id", (T,), PAYEE, 60, None, False),
    "f.senders_15m": ("distinct", "account_id", (T,), PAYEE, 15, None, True),
    "f.senders_to_cp_60m": ("distinct", "account_id", (T,), PAYEE, 60, None, True),
    "f.small_card_10m": ("count", None, (C,), CARD, 10, lambda e: e["amount"] <= 100, False),
    "f.tr_max_60m": ("max", "amount", (T,), ACC, 60, None, False),
}
for n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{n}m"] = ("count", None, (L,), CUST, n, failed, False)
for n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{n}m"] = ("count", None, OUT, ACC, n, None, False)
for n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{n}m"] = ("sum", "amount", OUT, ACC, n, None, False)

BUILTINS = {"account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg", "counterparty.is_new",
            "counterparty.first_seen_days", "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add"}
EVENT_FIELDS = {"event." + p for p in (
    "type amount account_id customer.id customer.segment customer.age_band customer.account_age_days "
    "customer.last_active_days customer.avg_monthly_out customer.home_geo geo device_id rail memo "
    "counterparty.account_id counterparty.bank counterparty.name counterparty.first_seen agent_id card_id merchant.id "
    "merchant.category merchant.country entry_mode biller_category source source_country success old_device_id "
    "new_device_id method beneficiary.account_id beneficiary.bank beneficiary.name ref_seq verdict").split()}
KEYWORDS = set(FEATURES) | BUILTINS | EVENT_FIELDS


def feature(name, ev, t, history):
    """history: [(epoch seconds, event)] in seq order."""
    agg, vpath, types, key, window, flt, inc = FEATURES[name]
    k = path(ev, key)
    if k is None:
        return None
    lo = None if window is None else t - window * 60
    hits = []
    for ts, e in reversed(history):
        if lo is not None and ts < lo:
            break
        if e["type"] in types and path(e, key) == k and (flt is None or flt(e)):
            if agg == "since":
                return (t - ts) // 60
            if agg == "last":
                return path(e, vpath)
            hits.append(e)
    if inc and ev["type"] in types and (flt is None or flt(ev)):
        hits.append(ev)
    if agg == "count":
        return len(hits)
    if agg in ("since", "last"):
        return None
    vals = [v for v in (path(e, vpath) for e in hits) if v is not None]
    if agg == "distinct":
        return len(set(vals))
    if agg == "sum":
        return sum(vals)
    return max(vals) if vals else None


def fact(name, ev, t, night):
    """Value of a keyword for this event; None means missing."""
    if name.startswith("event."):
        return path(ev, name[6:])
    if name in FEATURES:
        return feature(name, ev, t, night.history)
    out = ev["type"] in MONEY_OUT
    if name == "account.balance":
        return night.balance[ev["account_id"]] if out else None
    if name == "txn.hour":
        return int(ev["ts"][11:13]) if out else None
    if name == "txn.geo_is_home":
        return ev["geo"] == ev["customer"]["home_geo"] if out and ev.get("geo") is not None and ev["type"] in (T, M) else None
    if name == "txn.amount_pct_of_monthly_avg":
        return ev["amount"] * 100 // max(1, ev["customer"]["avg_monthly_out"]) if out else None
    if ev["type"] != T or not name.startswith("counterparty."):
        return None
    cp = ev["counterparty"]
    if name == "counterparty.is_new":
        return cp["first_seen"] is None
    if name == "counterparty.first_seen_days":
        if cp["first_seen"] is None:
            return None
        return (date.fromisoformat(ev["ts"][:10]) - date.fromisoformat(cp["first_seen"])).days
    if name == "counterparty.confirmed_fraud":
        return cp["account_id"] in night.fraud_payees
    if name == "counterparty.mins_since_beneficiary_add":
        for ts, e in reversed(night.history):
            if e["type"] == "BENEFICIARY_ADD" and e["customer"]["id"] == ev["customer"]["id"] \
                    and e["beneficiary"]["account_id"] == cp["account_id"]:
                return (t - ts) // 60
    return None
