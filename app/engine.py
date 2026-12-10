"""Nights: ordering, idempotency, ledger and the decision pipeline (Problem Statement 6 and 10)."""
import asyncio
import json
import logging
from collections import OrderedDict

from . import llm
from .compiler import compile_text
from .rules import Ruleset
from .validate import MONEY, MONEY_IN, ApiError, parse_ts, validate

log = logging.getLogger("night-watch")
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
MAX_NIGHTS = 3000
_compiled = {}      # rule text -> compiled rule


def canonical(ev):
    """Identity of a delivery. A duplicate may carry another received_at (organizers' clarification)."""
    return json.dumps({k: v for k, v in ev.items() if k != "received_at"}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


async def compile_rule(text):
    if text not in _compiled:
        try:
            rule, sure, notes = compile_text(text)
        except Exception:
            log.exception("compiler crashed on: %s", text)
            rule, sure, notes = None, False, ["crash"]
        if not sure or (llm.ENABLED and llm.ALL):
            if not sure:
                log.warning("unsure %s about: %s", notes, text)
            better = await llm.read_rule(text)
            if better is None:
                return rule          # not cached, so a later night may ask the model again
            # the model sometimes calls a known fact undefined; a sure parser knows better
            if not (sure and llm.knows_all(rule["when"]) and not llm.knows_all(better["when"])):
                rule = better
        if len(_compiled) > 20000:
            _compiled.clear()
        _compiled[text] = rule
    return _compiled[text]


async def compile_ruleset(rs):
    live = [r for r in rs["rules"] if r["enabled"]]
    done = await asyncio.gather(*(compile_rule(r["text"]) for r in live))
    # a rule nobody could read never matches; the rest of the ruleset still runs
    return Ruleset(rs["default"], [{**c, "id": r["id"], "priority": r["priority"]} for r, c in zip(live, done) if c])


class Slot:
    """One accepted seq: waiting for its turn, then answered."""
    __slots__ = ("ev", "payload", "future", "deadline", "ruleset", "t")

    def __init__(self, ev, payload, loop):
        self.ev, self.payload, self.future = ev, payload, loop.create_future()
        self.t = parse_ts(ev["ts"])
        self.deadline, self.ruleset = 0.0, None


class Night:
    def __init__(self, config):
        self.gap = config["gap_timeout_ms"] / 1000
        self.capacity = config["hold_capacity_per_hour"]
        self.balance = {a["account_id"]: a["balance"] for a in config["accounts"]}
        self.ruleset = Ruleset(config["rules"]["default"])
        self.history, self.frozen, self.fraud_payees = [], set(), set()
        self.holds, self.held_per_hour = {}, {}
        self.processed = {}                # seq -> event
        self.slots, self.waiting = {}, {}  # every accepted seq / those not processed yet
        self.next = 1
        self.timer = None

    # ---------------------------------------------------------- delivery
    def submit(self, ev):
        seq, payload = ev["seq"], canonical(ev)
        slot = self.slots.get(seq)
        if slot:
            if slot.payload != payload:
                raise ApiError(409, "PAYLOAD_MISMATCH")
            return slot.future
        if seq < self.next:
            raise ApiError(409, "STALE_SEQ")
        if ev["type"] in MONEY and (ev["account_id"] not in self.balance or (
                ev.get("rail") == "INTERNAL" and ev["type"] == "TRANSFER" and ev["counterparty"]["account_id"] not in self.balance)):
            raise ApiError(400, "UNKNOWN_ACCOUNT")
        loop = asyncio.get_running_loop()
        slot = self.slots[seq] = self.waiting[seq] = Slot(ev, payload, loop)
        slot.deadline = loop.time() + self.gap
        if ev["type"] in ("SESSION_START", "RULES_UPDATE"):
            rs = ev["config"]["rules"] if ev["type"] == "SESSION_START" else ev["rules"]
            slot.ruleset = loop.create_task(compile_ruleset(rs))
            slot.ruleset.add_done_callback(lambda _: self.drain())
        self.drain()
        return slot.future

    def drain(self):
        """Process everything whose turn has come; give up gaps whose time is over."""
        if self.timer:
            self.timer.cancel()
            self.timer = None
        loop = asyncio.get_running_loop()
        while self.waiting:
            slot = self.waiting.get(self.next)
            if slot is None:
                # the wait for a gap starts when the first event beyond it arrives
                deadline = min(s.deadline for s in self.waiting.values())
                if loop.time() < deadline:
                    self.timer = loop.call_at(deadline + 0.001, self.drain)
                    return
                self.next = min(self.waiting)
                continue
            if slot.ruleset and not slot.ruleset.done():
                return                      # its done callback drains again
            del self.waiting[self.next]
            self.next += 1
            try:
                body = self.process(slot)
            except Exception:
                log.exception("processing failed")
                body = dict(ACK)
            if not slot.future.done():
                slot.future.set_result((200, json.dumps(body, ensure_ascii=False).encode()))

    # ---------------------------------------------------------- pipeline
    def process(self, slot):
        ev, t = slot.ev, slot.t
        typ = ev["type"]
        if slot.ruleset:
            self.ruleset = slot.ruleset.result()
            body = dict(ACK)
        elif typ == "ANALYST_VERDICT":
            self.verdict(ev)
            body = dict(ACK)
        elif typ in MONEY:
            body = self.money(ev, t)
        else:
            body = dict(ACK)
        self.history.append((t, ev))
        self.processed[ev["seq"]] = ev
        return body

    def verdict(self, ev):
        ref = self.processed.get(ev["ref_seq"])
        if ref is None:
            return
        hold = self.holds.pop(ev["ref_seq"], None)
        if hold:
            if ev["verdict"] == "FRAUD":
                self.balance[ref["account_id"]] += ref["amount"]
            else:
                self.credit_internal(ref)
        if ev["verdict"] == "FRAUD" and ref["type"] == "TRANSFER":
            self.fraud_payees.add(ref["counterparty"]["account_id"])

    def credit_internal(self, ev):
        if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL":
            self.balance[ev["counterparty"]["account_id"]] += ev["amount"]

    def money(self, ev, t):
        acc, amount = ev["account_id"], ev["amount"]

        def reply(decision, reasons, matched=(), actions=(), facts=None, why=""):
            return {"decision": decision, "reason_codes": list(reasons), "matched_rules": list(matched), "actions": list(actions),
                    "balance_after": self.balance[acc], "facts": facts or {}, "explanation": why}
        if ev["type"] in MONEY_IN:
            self.balance[acc] += amount
            return reply("APPROVE", ["NONE"], why=f"Money coming in is always credited: {amount} Taka.")
        if acc in self.frozen:
            return reply("DECLINE", ["ACCOUNT_FROZEN"], why=f"Account {acc} was frozen earlier tonight.")
        if self.balance[acc] < amount:
            return reply("DECLINE", ["INSUFFICIENT_FUNDS"],
                         why=f"The available balance {self.balance[acc]} is lower than the amount {amount}.")
        decision, reasons, matched, freeze, facts = self.ruleset.evaluate(ev, t, self)
        why = f"by {', '.join(matched)} ({', '.join(reasons)})" if matched else "by default, no rule matched"
        if decision == "HOLD":
            hour = ev["ts"][:13]
            if self.held_per_hour.get(hour, 0) >= self.capacity:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
                why += "; the rules said HOLD but the analysts' capacity for this hour is used up"
            else:
                self.held_per_hour[hour] = self.held_per_hour.get(hour, 0) + 1
                self.holds[ev["seq"]] = True
        actions = []
        if decision == "DECLINE":
            if freeze:
                self.frozen.add(acc)
                actions = [{"type": "FREEZE", "account_id": acc}]
        else:
            self.balance[acc] -= amount
            if decision == "APPROVE":
                self.credit_internal(ev)
        if facts:
            why += "; facts: " + ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in facts.items())
        return reply(decision, reasons, matched, actions, facts, f"{decision} {why}.")


class Engine:
    def __init__(self):
        self.nights = OrderedDict()

    async def decide(self, raw):
        """-> (status, body bytes)"""
        try:
            ev = self.parse(raw)
            validate(ev)
            night = self.nights.get(ev["session_id"])
            if night is None:
                if ev["type"] != "SESSION_START":
                    raise ApiError(400, "UNKNOWN_SESSION")
                night = self.nights[ev["session_id"]] = Night(ev["config"])
                if len(self.nights) > MAX_NIGHTS:
                    self.nights.popitem(last=False)
            # shield: a dropped connection must not cancel the answer its duplicate will need
            return await asyncio.shield(night.submit(ev))
        except ApiError as e:
            return e.status, json.dumps({"error": e.code}).encode()

    @staticmethod
    def parse(raw):
        def bad(_):
            raise ValueError
        try:
            ev = json.loads(raw.decode("utf-8"), parse_constant=bad)
        except (ValueError, RecursionError):
            raise ApiError(400, "MALFORMED_JSON")
        if not isinstance(ev, dict):
            raise ApiError(400, "MALFORMED_JSON")
        return ev
