"""Request validation (Problem Statement 7 and 8.4)."""
import re
from datetime import date, datetime


class ApiError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status, self.code = status, code


MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY = MONEY_OUT | MONEY_IN
TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+06:00", re.ASCII)
DAY = re.compile(r"\d{4}-\d\d-\d\d", re.ASCII)


def missing():
    raise ApiError(400, "MISSING_FIELD")


def invalid():
    raise ApiError(400, "INVALID_FIELD")


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def parse_ts(v):
    """Epoch seconds."""
    if not isinstance(v, str) or not TS.fullmatch(v):
        invalid()
    try:
        return int(datetime.fromisoformat(v).timestamp())
    except (ValueError, OverflowError):
        invalid()


def string(v):
    if not isinstance(v, str):
        invalid()


def ident(v):
    if not isinstance(v, str) or not v:
        invalid()


def positive(v):
    if not is_int(v) or v <= 0:
        invalid()


def natural(v):
    if not is_int(v) or v < 0:
        invalid()


def integer(v):
    if not is_int(v):
        invalid()


def boolean(v):
    if not isinstance(v, bool):
        invalid()


def enum(*values):
    def check(v):
        if not isinstance(v, str) or v not in values:
            invalid()
    return check


def block(spec, nullable=()):
    def check(v):
        if not isinstance(v, dict):
            invalid()
        for k, fn in spec.items():
            if k not in v or (v[k] is None and k not in nullable):
                missing()
        for k, fn in spec.items():
            if v[k] is not None:
                fn(v[k])
    return check


def day(v):
    if not isinstance(v, str) or not DAY.fullmatch(v):
        invalid()
    try:
        date.fromisoformat(v)
    except ValueError:
        invalid()


def array(fn):
    def check(v):
        if not isinstance(v, list):
            invalid()
        for x in v:
            fn(x)
    return check


CUSTOMER = block({
    "id": ident,
    "segment": enum("STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"),
    "age_band": enum("18-25", "26-35", "36-45", "46-59", "60+"),
    "account_age_days": natural, "last_active_days": natural, "avg_monthly_out": natural,
    "home_geo": string})
COUNTERPARTY = block({"account_id": ident, "bank": string, "name": string, "first_seen": day}, nullable=("first_seen",))
BENEFICIARY = block({"account_id": ident, "bank": string, "name": string})
MERCHANT = block({"id": ident, "category": string, "country": string})
DECISION = enum("APPROVE", "HOLD", "DECLINE")
RULESET = block({
    "version": string,
    "default": block({"decision": DECISION, "reason": string}),
    "rules": array(block({"id": string, "priority": integer, "enabled": boolean, "text": string}))})
CONFIG = block({
    "night_start": parse_ts, "night_end": parse_ts, "hold_capacity_per_hour": natural, "gap_timeout_ms": natural,
    "accounts": array(block({"account_id": ident, "customer_id": ident, "balance": integer})),
    "rules": RULESET})

_money = {"customer": CUSTOMER, "account_id": ident, "amount": positive}
FIELDS = {
    "ANALYST_VERDICT": {"ref_seq": positive, "verdict": enum("FRAUD", "LEGIT")},
    "BENEFICIARY_ADD": {"customer": CUSTOMER, "beneficiary": BENEFICIARY},
    "BILL_PAY": {**_money, "biller_category": string},
    "CARD_TXN": {**_money, "card_id": ident, "merchant": MERCHANT, "entry_mode": enum("ONLINE", "POS")},
    "DEVICE_CHANGE": {"customer": CUSTOMER, "old_device_id": string, "new_device_id": string},
    "LOGIN": {"customer": CUSTOMER, "device_id": string, "geo": string, "success": boolean},
    "MFS_CASHOUT": {**_money, "agent_id": string, "geo": string},
    "PASSWORD_RESET": {"customer": CUSTOMER, "device_id": string, "method": string},
    "REMITTANCE_IN": {**_money, "source_country": string},
    "RULES_UPDATE": {"rules": RULESET},
    "SALARY_CREDIT": {**_money, "source": string},
    "SESSION_END": {},
    "SESSION_START": {"config": CONFIG},
    "SIM_SWAP": {"customer": CUSTOMER},
    "TRANSFER": {**_money, "rail": enum("NPSB", "BEFTN", "RTGS", "INTERNAL"), "device_id": string, "geo": string,
                 "counterparty": COUNTERPARTY},
}
ENVELOPE = {"session_id": ident, "seq": positive, "ts": parse_ts, "received_at": parse_ts}


def validate(ev):
    """Raise ApiError unless `ev` is a well-formed event."""
    for k in ("session_id", "seq", "type", "ts", "received_at"):
        if ev.get(k) is None:
            missing()
    typ = ev["type"]
    if not isinstance(typ, str):
        invalid()
    if typ not in FIELDS:
        raise ApiError(400, "UNKNOWN_TYPE")
    spec = FIELDS[typ]
    for k in spec:
        if ev.get(k) is None:
            missing()
    for k, fn in ENVELOPE.items():
        fn(ev[k])
    for k, fn in spec.items():
        fn(ev[k])
    if typ in ("TRANSFER", "MFS_CASHOUT") and ev.get("memo") is not None:
        string(ev["memo"])
    if parse_ts(ev["received_at"]) < parse_ts(ev["ts"]):
        invalid()
    if typ == "SESSION_START" and ev["seq"] != 1:
        invalid()
