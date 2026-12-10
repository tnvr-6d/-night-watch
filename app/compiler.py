"""Compile the desk's spoken English into exact rules (Rule Language 1.7).

Stages: protect quoted text -> cut out the outcome -> normalise comparisons, lists and
kinds -> split into leaves and connectives -> resolve each leaf to a keyword -> parse the
and/or/not structure. `confident` is False when something was not understood.
"""
import re
from functools import lru_cache

UNDEF = "undefined"
NUMWORD = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}
NW = "|".join(NUMWORD)
REASONS = {"account takeover": "ACCOUNT_TAKEOVER", "mule activity": "MULE_ACTIVITY",
           "social engineering scam": "SOCIAL_ENGINEERING_SCAM", "card testing": "CARD_TESTING",
           "dormant reactivation": "DORMANT_REACTIVATION", "no fraud reason": "NONE"}

# ---------------------------------------------------------------- published enums
KINDS = [("TRANSFER", r"transfers?"), ("MFS_CASHOUT", r"(?:mfs |mobile financial services? )?cash[- ]?outs?"),
         ("CARD_TXN", r"card (?:payment|transaction)s?"), ("BILL_PAY", r"bill payments?"),
         ("SALARY_CREDIT", r"salary credits?"), ("REMITTANCE_IN", r"(?:incoming )?remittances?"),
         ("SIM_SWAP", r"sim swaps?"), ("DEVICE_CHANGE", r"device changes?"),
         ("PASSWORD_RESET", r"password resets?"), ("BENEFICIARY_ADD", r"beneficiary adds?"),
         ("ANALYST_VERDICT", r"analyst verdicts?"), ("LOGIN", r"log-?ins?")]
RAILS = [(r, r.lower()) for r in ("NPSB", "BEFTN", "RTGS")] + [("INTERNAL", r"internal(?:ly)?(?: transfers?| rail)?")]
SEGMENTS = [("STUDENT", r"students?(?: customers?)?"), ("SALARIED", r"salaried(?: customers?)?"),
            ("BUSINESS", r"business(?:es)?(?: customers?)?"), ("ELDERLY", r"elderly(?: customers?)?"),
            ("EXPAT_FAMILY", r"expat(?:riate)?[ _-]famil(?:y|ies)(?: customers?)?"),
            ("GENERAL", r"general(?: customers?| segment)?")]
AGES = [("18-25", r"18(?:-| to )25"), ("26-35", r"26(?:-| to )35"), ("36-45", r"36(?:-| to )45"),
        ("46-59", r"46(?:-| to )59"),
        ("60+", r"(?:60\+|60 or (?:more|older|over)|60 years(?: old)? or (?:more|older)|at least 60)")]
MODES = [("ONLINE", r"online"), ("POS", r"(?:at |in )?(?:an? |the )?(?:point[- ]of[- ]sale|pos)(?: terminal)?")]
VERDICTS = [("FRAUD", r"fraud"), ("LEGIT", r"legit(?:imate)?")]
ENUMS = {"event.type": KINDS, "event.rail": RAILS, "event.customer.segment": SEGMENTS,
         "event.customer.age_band": AGES, "event.entry_mode": MODES, "event.verdict": VERDICTS}

BOOL_FACTS = {"counterparty.is_new", "counterparty.confirmed_fraud", "txn.geo_is_home", "event.success"}


class Ctx:
    def __init__(self):
        self.quotes, self.lists, self.notes = [], [], []


def _enum_exact(s):
    s = s.strip()
    for fact, table in ENUMS.items():
        for val, pat in table:
            if re.fullmatch(pat, s):
                return fact, val
    return None


# ---------------------------------------------------------------- outcome
DEC = r"\b(approv(?:e|ed|es|ing|al)|hold|held|holds|holding|declin(?:e|ed|es|ing))\b"
OBJ = (r"(?: (?:it|them|this|that|the (?:payment|transaction|event|money)|this (?:payment|transaction|event|one)))?")
OUTCOME = [
    ("stop", r"(?:(?:don't|do not|don’t|without|not|never|no need to|stop and don't) )?(?:bother(?:ing)? )?(?:check(?:ing)?|look(?:ing)? at|run(?:ning)?) any (?:further|more|other) rules?(?: after (?:that|this|it))?"),
    ("stop", r"(?:no|any) (?:further|more|other|later) rules?(?: (?:are|is|get|gets|need|needs|should|to|be|being|checked|checking|after|that|this))*"),
    ("cont", r"(?:(?:still|but|just) )?(?:keep|keeps|keeping|kept|carry|carrying|continue|continuing|go|going)(?: on)?(?: to)? check(?:ing)?(?: (?:through|on))?(?: (?:all )?(?:the )?(?:rest|remaining|other|later)(?: of)?(?: (?:the|your|our))?(?: rules?)?)?"),
    ("freeze", r"(?:freez(?:e|es|ing)|froze|frozen) (?:the|this|that|their) account(?: too| as well)?|(?:the |their )?account (?:is |gets |should be |must be |also )*frozen"),
]


def _cut_outcome(t, ctx):
    out = {"decision": None, "reason": None, "freeze": False, "stop": None}

    def cut(pat, fn):
        nonlocal t
        m = re.search(pat, t)
        if m:
            fn(m)
            t = t[:m.start()] + " ¦ " + t[m.end():]
        return m
    for kind, pat in OUTCOME:
        if kind == "stop":
            if out["stop"] is None:
                cut(pat, lambda m: out.__setitem__("stop", True))
        elif kind == "cont":
            if out["stop"] is None:
                cut(pat, lambda m: out.__setitem__("stop", False))
        else:
            cut(pat, lambda m: out.__setitem__("freeze", True))
    rp = "|".join(r.replace(" ", r"[ -]") for r in REASONS)
    cut(r"(?:(?:and |then )?(?:record|mark|label|treat|log|report|call|class|put)\w*(?: it| this)?(?: down)? )?(?:(?:as|with|for|under|giving|citing|being|to)(?: the reason)?(?: of| being)? )?(?:an? |the )?(?:suspected |possible )?(" + rp + r")(?: as the reason| given)?",
        lambda m: out.__setitem__("reason", REASONS[m.group(1).replace("-", " ")]))

    # prefer a decision word next to a cut marker or followed by an object
    best = None
    for m in re.finditer(DEC + OBJ, t):
        near = "¦" in t[m.end():m.end() + 45] or "¦" in t[max(0, m.start() - 12):m.start()]
        obj = m.group(0) != m.group(1)
        sc = 2 * obj + near
        if best is None or sc > best[0]:
            best = (sc, m)
    if best:
        m = best[1]
        w = m.group(1)
        out["decision"] = "APPROVE" if w.startswith("ap") else "HOLD" if w.startswith("h") else "DECLINE"
        tail = re.match(r"(?: back)?(?:,? (?:for|so|until|and leave it (?:for|to)|and send it to|to be (?:reviewed|checked) by)(?: that)? (?:the |our )?analysts?(?: (?:to|can|will)? ?(?:review|check|look at|look into|look|decide|see)(?: it)?(?: on)?)?)", t[m.end():])
        e = m.end() + (tail.end() if tail else 0)
        pre = re.search(r"(?:(?:the )?(?:payment|transaction|event|it) (?:is|gets|should be|must be|has to be) |(?:you |we )?(?:should|must|have to|need to) )$", t[:m.start()])
        s = pre.start() if pre else m.start()
        t = t[:s] + " ¦ " + t[e:]
    for k in ("decision", "reason", "stop"):
        if out[k] is None:
            ctx.notes.append("outcome:" + k)
    return t, out


GLUE = (r"(?:and|then|so|also|please|it|we|you|should|must|to|the|if|when|once|that|this|matches|match|matched|happens|is|are|"
        r"true|case|in|those|these|do|does|for|of|rule|rules|after|afterwards|anyway|either|way|but|just|with|payment|any|"
        r"applies|fits|as|well|done|such|a|an|event|all|both|whenever|holds|meets|which|met|have|has|been|by|what|now|simply|"
        r"same|time|even|still|on|from|there|here|be|will|whole|thing|cases?|reason|every|each|one|condition|conditions)")


def _condition_text(t):
    frags = [f.strip() for f in t.split("¦")]

    def junk(f):
        return not re.sub(r"[^\w<]+", "", re.sub(r"\b" + GLUE + r"\b", "", f))
    good = [f for f in frags if not junk(f)]
    ok = len(good) == 1
    c = " , ".join(good)
    # sentences that only point back ("when that happens,")
    parts = [p for p in re.split(r"(?<=[.;!])\s+", c) if not junk(p)]
    c = " ".join(parts)
    c = re.sub(r"^[\s,.;:—–-]+", "", c)
    while True:
        n = re.sub(r"^(?:and|then|but|so|if|when|whenever|where|wherever|once|in case|in the event that|for|only|provided|given|as long as|every time|each time|any time|anytime|should it be that|suppose|it)\b(?! is not the case)(?!'s| is)[\s,:]*", "", c)
        if n == c:
            break
        c = n
    while True:
        n = re.sub(r"[\s,.;:—–-]+$", "", c)
        n = re.sub(r"(?:^|[\s,])(?:and|then|so|please|we|you|should|must|just|simply|to|do this|in that case|when that happens|if so|the (?:payment|event))$", "", n)
        if n == c:
            break
        c = n
    return c, ok


# ---------------------------------------------------------------- normalisation
N = r"(?:the number )?(-?\d+)"
UNITW = r"((?: (?!and\b|or\b|the\b|but\b)[a-z%][\w%'-]*){0,4}?)"


def _comparisons(t):
    t = re.sub(r"(?:greater|more|higher|larger) than or (?:equal|the same as|exactly)(?: to)? " + N, r"<ge:\1>", t)
    t = re.sub(r"(?:less|fewer|lower|smaller) than or (?:equal|the same as|exactly)(?: to)? " + N, r"<le:\1>", t)
    t = re.sub(r"(?<![\w:<.-])" + N + UNITW + r",? or (?:more|greater|higher|longer|older|later|larger|bigger)\b(?! than)", r"<ge:\1>\2", t)
    t = re.sub(r"(?<![\w:<.-])" + N + UNITW + r",? or (?:less|fewer|lower|shorter|smaller|earlier|newer|younger|sooner)\b(?! than)", r"<le:\1>\2", t)
    t = re.sub(r"\b(?:at least|no less than|not less than|no fewer than|not fewer than|a minimum of|no lower than|no smaller than|no earlier than) (?:a total of )?" + N, r"<ge:\1>", t)
    t = re.sub(r"\b(?:at most|no more than|not more than|a maximum of|no greater than|no higher than|no larger than|no longer than|no later than|no older than) " + N, r"<le:\1>", t)
    t = re.sub(r"\b(?:(?:more|greater|higher|larger|longer|bigger|older|later) than|exceed(?:s|ed|ing)?) " + N, r"<gt:\1>", t)
    t = re.sub(r"\b(?:less|fewer|lower|smaller|shorter|newer|younger|earlier) than " + N, r"<lt:\1>", t)
    return t


ENUM_ITEM = "|".join(p for tab in ENUMS.values() for _, p in tab)
QITEM = r"(?:the (?:string|text|word|words|value|country|category|place|city|name|phrase) |or |and )?(?:the string )?<q\d+>"
VITEM = r"(?:" + QITEM + r"|(?:the )?(?:number |boolean |value )?(?:-?\d+(?! to \d|\+| or (?:more|older|over)\b(?! than))|true|false|null)(?![\w:-]))"
EITEM = r"(?:(?:an? |the |by |aged |sent by |over )?(?:" + ENUM_ITEM + r")(?: (?:rail|customers?|segment|payments?))?(?=\s*(?:[,;.:/)—–¦]|$|(?:and|or|nor|but)\b))|<q\d+>)"
LSEP = r"(?:\s*[,;/]\s*(?:and |or |nor )?|\s+(?:and|or|nor)\s+)"


def _lists(t, ctx):
    def values(s):
        vals = []
        for part in re.finditer(r"<q(\d+)>|(?<![\w:-])(-?\d+)(?![\w:+-]| to \d| or (?:more|older|over)\b(?! than))|\b(true|false|null)\b", s):
            if part.group(1) is not None:
                vals.append(ctx.quotes[int(part.group(1))])
            elif part.group(2) is not None:
                vals.append(int(part.group(2)))
            else:
                vals.append({"true": True, "false": False, "null": None}[part.group(3)])
        return vals

    def add(op, vals, hint=None):
        ctx.lists.append((op, vals, hint))
        return f" <l{len(ctx.lists) - 1}> "

    # empty lists of values
    def empty(m):
        pre = m.group(0)
        op = "contains_any" if re.search(r"contain|includ|mention", pre) else "not_in" if re.search(r"none|not", m.group("q")) else "in"
        return add(op, [])
    t = re.sub(r"(?:(?:contain|includ|mention)\w* )?(?:is |are |equals )?(?P<q>one|any(?: one)?|none|not one|some|at least one)(?: of)? (?:of )?(?:(?:the )?(?:values|items|words|elements|entries|texts|strings) (?:in|of|from) )?(?:an |the |this )?empty (?:list|set)(?: of (?!conditions)\w+)?(?:,? ignoring (?:upper and lower )?case)?(?:,? which (?:is|are|gives|can|comes out|makes|means|counts)[ \w]*?(?:always|never|true|false)(?: be)?(?: true| false| met)?)?", empty, t)

    PRE = r"(?P<q>\b(?:any one|one|none|any|some|at least one|neither)) of(?: (?:these|the following|this list|the list|those|them|just|only|the))?(?: (?:" + NW + r"))?(?: (?:values?|words?|phrases?|texts?|strings?|countries|country|categories|category|cities|places?|names?|numbers?|terms?|banks?|items?|single|option|options|methods?|entries|rails?|segments?|groups?|bands?|types?|kinds?|one))*(?P<c>,? ?\(?(?:ignoring|regardless of|whatever the) (?:upper and lower |upper or lower )?case\)?)?\s*[:,—–-]?\s*"

    def vlist(m):
        before = t[max(0, m.start() - 60):m.start()]
        before = re.split(r"[;.]|, (?:and|or) ", before)[-1]
        q = m.group("q")
        if m.group("c") or re.search(r"(?:contain|includ|mention|has|have|having)\w*(?: \w+){0,3} ?$", before.rstrip()):
            op = "contains_any"
        else:
            op = "not_in" if q in ("none", "neither") else "in"
        noun = re.search(r"\b(?:countr|categor|cit|place|bank|name|method|rail|segment)\w*", m.group(0)[:m.start("items") - m.start()])
        return (" " + noun.group(0) if noun else "") + add(op, values(m.group("items")))
    t = re.sub(PRE + r"(?P<items>" + VITEM + r"(?:" + LSEP + VITEM + r")*)", vlist, t)

    def elist(m):
        items, hint = [], None
        for part in re.split(LSEP, m.group("items")):
            part = re.sub(r"^(?:an? |the |by |aged |sent by |over )", "", part.strip())
            e = _enum_exact(part) or _enum_exact(re.sub(r" (?:rail|customers?|segment|payments?)$", "", part))
            if e:
                hint = hint or e[0]
                items.append(e[1])
            elif re.fullmatch(r"<q(\d+)>", part):
                items.append(ctx.quotes[int(part[2:-1])])
        return (m.group("lead") or "") + add("not_in" if m.group("q") in ("none", "neither") else "in", items, hint)
    PREE = r"(?P<lead>\b(?:is|are|'s|was|by|as|equals|being|from|aged|used|via|over|through|sent|band|segment|rail|type|on|in|falls|belongs to|at) )" + PRE
    # ages contain "or", so protect them first
    t = re.sub(PREE + r"(?P<items>" + EITEM + r"(?:" + LSEP + EITEM + r")*)(?![\w-])", elist, t)
    t = re.sub(r",? ?\(?(?:ignoring|regardless of|whatever the) (?:upper and lower |upper or lower )?case\)?,?", " ", t)
    return t


KT, KM, KC, KB = r"transfers?", r"(?:mfs )?cash[- ]?outs?", r"card payments?", r"bill payments?"
A_ = r"(?:an? |earlier )?"


def _kinds(t):
    sep = r"(?:,? (?:and|or|and/or) |, ?)"
    four = A_ + KT + sep + A_ + KM + sep + A_ + KC + sep + A_ + KB
    t = re.sub(r"(?:(?:outgoing|out-going) payments?(?: of any kind)?)?[ ,]*[(—–-]*\s*(?:(?:that is|meaning|i\.e\.|counting|whether|be it|being|any of|either|so)[ ,]*)?" + four + r"\s*[)—–]*(?: of any kind)?,?", " outpay ", t)
    t = re.sub(r"\boutgoing payments?\b", "outpay", t)
    t = re.sub(r"outpay\s+(?:\(\s*)?outpay", "outpay", t)
    t = re.sub(r"(?:either )?" + A_ + r"\b(?:" + KT + r",? (?:or|and) " + A_ + KM + r"|" + KM + r",? (?:or|and) " + A_ + KT + r")(?! (?:of|is|was|that is) (?:this|made))", " trcash ", t)
    t = re.sub(r"\b(?:logged in or (?:sent|made)(?: an?| any)? transfers?|(?:sent|made)(?: an?| any)? transfers? or logged in)\b", " had trlogin ", t)
    t = re.sub(r"\b(?:" + KT + r",? (?:or|and) " + A_ + r"log-?ins?|log-?ins?,? (?:or|and) " + A_ + KT + r")\b(?! attempt)", " trlogin ", t)
    return t


CONST = [
    (r"(?:all|every one|each)(?: of)? (?:of )?(?:the conditions (?:in|of) )?an empty (?:list|group|set)(?: of conditions)?(?: (?:is|are|being))?(?: all)?(?: met| true| satisfied| hold)?(?:,? which (?:is|are) always (?:true|met|the case))?", " <true> "),
    (r"(?:any|any one|at least one|one|some)(?: of)? (?:of )?(?:the conditions (?:in|of) )?an empty (?:list|group|set) of conditions(?: (?:is|are|being))?(?: met| true| satisfied| holds?)?(?:,? which (?:is|are) never (?:true|met|the case))?", " <false> "),
]

TAILC = r"(?:(?: (?!(?:the|if|a|an|it)\b)[a-z']+){0,9}\s*[:—–])"
OPENERS = [
    (r"\b(?:it's|it is|it isn't|it is also|that it is) not (?:the case|true) (?:that|when)\b:?|\b(?:it isn't|it's not) (?:the case|true) that\b:?|\bnot the case that\b:?", "N"),
    (r"\b(?:any one|any|at least one|one or more|one|either one|either) of (?:(?:these|the following|those|the|this) )?(?:(" + NW + r") )?(?:(?:things?|conditions?|checks?|is|are|holds?|apply|applies|cases?|signs?|facts?|statements?|situations?) ?)*(?:(?:true|met|so|the case|satisfied|happening|happens|enough|to be true) ?)*(?:" + TAILC + r"|\s*[:—–])", "ANY"),
    (r"\b(?:both|all|every one|each|each one)(?: (" + NW + r"))? of (?:these|the following|those|this)\b(?: (" + NW + r"))?" + r"(?:" + TAILC + r"|\s*[:—–])", "ALL"),
    (r"\b(?:(?:these|the following|all|the|all of these|all these) )*(" + NW + r") (?:\w+ )?(?:things|conditions|checks|facts|signs|points|statements)\b" + r"(?:" + TAILC + r"|\s*[:—–])", "ALL"),
    (r"\b(?:all|everything) (?:the following|of the following|these|this|below)(?: \w+){0,5}\s*:", "ALL"),
    (r"\b(?:the following|these)(?: \w+){0,3} (?:all|both) (?:\w+ ?){0,4}:", "ALL"),
    (r"\b(?:any one|any|at least one|one or more) of (?:these|the following)\b(?: \w+ true)?,?", "ANY"),
    (r"\ball of (?:these|the following)\b,?", "ALL"),
    (r"\beither\b", "EITHER"),
    (r"\bboth\b(?! ends)", "BOTH"),
]
FLUFF = (r"\bon top of (?:both of |all of )?(?:that|those|these|this)\b,?|\bin addition(?: to (?:that|this|those))?\b,?|\bat the same time\b|\bat once\b|"
         r"\bas well\b(?! as)|\bbesides(?: that)?\b,?|\bwhat's more\b,?|\bmoreover\b,?|\bfurthermore\b,?|\btogether with that\b|"
         r"\(?both ends (?:of the window )?(?:are )?(?:included|counted|inclusive)\)?|\bwith both ends (?:of the window )?(?:included|counted)\b|\bin taka\b|\bin whole taka\b|\bin minutes\b|\bin days\b|\brounded down\b,?|\bin whole minutes\b")

# ---------------------------------------------------------------- leaf resolution
WIN = re.compile(r"(?:\b(?:in|over|during|across|within|for|of|from|through|throughout)\b )?(?:\b(?:the|these|those|its|their|a|any)\b )?(?:\b(?:last|past|previous|preceding|prior|latest|final)\b )?(?<![:\w])(\d+)[- ]minutes?(?: window| period| stretch)?(?: (?:just |right |immediately |leading |running |up |that |ending |came )*(?:before|up to|to|preceding|prior to|with|at|until)(?: (?:this|the|it|current|and including)(?: (?:one|event|payment|transaction|transfer|moment|current|latest))*)?)?")
CMP = re.compile(r"<(ge|le|gt|lt):(-?\d+)>")
OPN = {"ge": "gte", "le": "lte", "gt": "gt", "lt": "lt"}


def has(p, s):
    return re.search(p, s) is not None


def _window(c):
    for m in WIN.finditer(c):
        s = m.group(0)
        if re.match(r"(?:in|over|during|across|within|throughout|through|for|from|of)? ?(?:the|these|those|its|their|a|any)? ?(?:last|past|previous|preceding|prior|latest|final)? ?\d", s) and \
           (has(r"^(?:in|over|during|across|within|throughout|the|last|past|previous|preceding|prior|for the|from the|of the|a )", s) or "window" in s):
            return int(m.group(1)), (c[:m.start()] + " " + c[m.end():])
    return None, c


INCL = r"\b(?:includ(?:ing|ed|es)|count(?:ing|ed|s)|with)\b[^<]{0,25}\b(?:this|current|it)\b|\bthis (?:one|event|payment|transaction|transfer|cash-out)(?: is| itself)? (?:included|counted|counts|also counts)|\b(?:this|current) (?:\w+ )?(?:too|also counts|as well)\b|\b(?:and|plus) this (?:one|event|payment|transfer|card payment|cash-out)\b|\bup to and including\b"
EXCL = r"\b(?:not (?:counting|including)|without (?:counting )?|excluding|leaving(?: out| aside)?|apart from|other than|except|does not count|doesn't count|is not counted|isn't counted|not counted)\b"


def _inclusive(c):
    c = re.sub(r"both ends[^,]*", "", c)
    if has(EXCL + r"[^<]{0,20}\b(?:this|current|it)\b|\b(?:this|current)[^<]{0,20}(?:not counted|does not count|doesn't count|excluded|left out|not included)", c):
        return False
    return has(INCL, c)


LOGINW = r"\blog(?:ged|ging|s)?[- ]?(?:in|on)s?\b|\bsign(?:ed)?[- ]in\b"
FAILW = r"\bfail|\bunsuccess|\b(?:didn't|did not|not|never) (?:work|succeed)|\bwrong\b"
DEVKEY = r"\b(?:same|this|the) device\b|\bdevice (?:used|behind)\b"
CUSTKEY = r"\b(?:same |this |the )?customer(?:'s)?\b|\bthey\b|\btheir\b"
NEWP = r"never (?:been )?paid|(?:not|n't|never) (?:yet )?(?:been )?(?:paid|sent)|\bnew (?:payee|to)|payees? (?:is|are|being) (?:\w+ )?new|first[- ]time payee|brand[- ]new|no earlier payment|new one"


def _windowed(c, w, cmps, ctx):
    """(fact, remaining comparisons) for phrases with a look-back window."""
    inc = _inclusive(c)
    pick = lambda d: (d.get(w, UNDEF))
    distinct = has(r"\b(?:different|distinct|unique|separate)\b", c)
    mx = has(r"\b(?:largest|biggest|highest|maximum|greatest)\b", c)
    sm = has(r"\b(?:total|totals|totalled|totaled|sum|sums|added|add|adds|altogether|combined|together|worth|value of)\b", c)
    cnt = has(r"\b(?:number of|how many|count of|times)\b", c)
    if distinct:
        if has(r"\bagents?\b", c):
            return pick({90: "f.agents_90m"}), cmps
        if has(r"(?:different|distinct|unique|separate) (?:\w+ ){0,2}devices?\b", c):
            return pick({60: "f.devices_60m"}), cmps
        if has(DEVKEY, c) or has(r"(?:different|distinct|unique|separate) (?:\w+ ){0,1}(?:customers|people|persons)", c) and not has(r"\bpayee", c):
            return pick({60: "f.dev_people_60m"}), cmps
        if has(r"\b(?:payee|accounts?|senders?|payers?)\b", c):
            if w == 60:
                return ("f.senders_to_cp_60m" if inc else "f.payers_60m"), cmps
            return pick({15: "f.senders_15m", 30: "f.cp_senders_30m"}), cmps
        return UNDEF, cmps
    if has(LOGINW, c) and has(FAILW, c):
        if has(r"\b(?:on|from|with|using|by|of|for) (?:the same|this|the) device\b|\bsame device\b|\bthis device\b|\bdevice (?:has|had|saw|used)\b", c):
            return pick({30: "f.dev_fail_30m"}), cmps
        return pick({20: "f.failed_logins_20m", 25: "f.failed_25m", 30: "f.failed_logins_30m",
                     45: "f.failed_logins_45m", 60: "f.failed_logins_60m"}), cmps
    out, trc, trl = "outpay" in c, "trcash" in c, "trlogin" in c
    card = has(r"\bcard\b", c) and not out
    cash = has(r"cash[- ]?out|\bcashed out", c) and not (out or trc)
    bill = has(r"\bbills?\b", c) and not out
    tr = has(r"\btransfer", c) and not (out or trc or trl)
    if mx:
        if card: return pick({30: "f.card_max_30m", 120: "f.card_max_120m"}), cmps
        if cash: return pick({45: "f.cash_max_45m"}), cmps
        if tr: return pick({60: "f.tr_max_60m"}), cmps
        return UNDEF, cmps
    if trc:
        big = [x for x in cmps if x[1] == 10000 and x[0] == "ge"]
        if len(cmps) > 1 and big:
            cmps = [x for x in cmps if x is not big[-1]]
        elif not big or len(cmps) == 1 and not cnt and cmps[0] is big[0]:
            return UNDEF, cmps
        elif len(cmps) == 1:
            cmps = []      # only the filter so far, threshold follows as an equality or list
        return pick({60: "f.dev_big_60m"}), cmps
    # "100000 Taka or more" over a window is a sum unless it counts payments
    taka = any(has(r"^ ?taka", c[x[3]:]) for x in cmps)
    if trl:
        return pick({60: "f.cust_amt_60m"}), cmps
    if out:
        if (sm or taka) and not cnt:
            if inc and w == 30:
                return "f.out_sum_30m_inc", cmps
            return pick({n: f"f.out_sum_{n}m" for n in (15, 30, 60, 90)}), cmps
        d = {n: f"f.out_count_{n}m" for n in (10, 15, 20, 25, 30)}
        d[60] = "f.out_cnt_60m"
        return pick(d), cmps
    if tr:
        if (sm or taka) and not cnt and has(NEWP, c):
            return pick({90: "f.out_new_sum_90m"}), cmps
        return UNDEF, cmps
    if card:
        small = [x for x in cmps if x[1] == 100 and x[0] == "le"]
        if len(cmps) > 1 or (cnt and cmps and has(r"(?:of|worth|for|amount (?:is|was|of)|whose amount \w+) $", c[:cmps[0][2]])):
            # one comparison is a filter on the amounts being counted
            if not small:
                return UNDEF, cmps
            s = small[-1] if len(small) < 2 else next((x for x in small if has(r"^ ?taka", c[x[3]:])), small[-1])
            return pick({10: "f.small_card_10m"}), [x for x in cmps if x is not s]
        if sm and not cnt:
            return UNDEF, cmps
        return pick({5: "f.card_cnt_5m", 10: "f.card_count_10m", 15: "f.card_txn_15m", 30: "f.card_30m"}), cmps
    if cash:
        if (sm or taka) and not cnt:
            return UNDEF, cmps
        return pick({10: "f.cashouts_10m", 60: "f.cash_count_60m"}), cmps
    if bill:
        if (sm or taka) and not cnt:
            return UNDEF, cmps
        return pick({20: "f.bills_20m"}), cmps
    return None, cmps


LASTW = r"\b(?:last|latest|most recent|previous|newest|preceding)\b"


def _plain(c, ctx):
    """Fact for phrases without a window. None when nothing is recognised."""
    valued = has(r"<q\d+>|<l\d+>|<miss>", c)
    mins = has(r"\bminutes?\b|\bhow long\b|\btime since\b|\bago\b", c)
    if has(r"\b(?:risk|score|rating|reputation|browser|ip address|velocity|nationality|credit history|temperature|weather)\b", c):
        return UNDEF
    if has(r"\bmemos?\b|\bnote\b|\bmessage\b", c):
        if has(LASTW + r"|\bearlier\b", c):
            return "f.last_out_memo" if "trcash" in c else "f.last_memo"
        return "event.memo"
    if has(r"beneficiar|\b(?:added|saved|add|save|adding|saving) (?:this |the |that )?(?:same )?(?:payee|them|it)|payee (?:was |being )?(?:last )?(?:added|saved)", c) :
        if mins: return "counterparty.mins_since_beneficiary_add"
        if has(r"\bbank\b", c): return "event.beneficiary.bank"
        if has(r"\bname\b", c): return "event.beneficiary.name"
        if has(r"\baccount\b", c): return "event.beneficiary.account_id"
        return "counterparty.mins_since_beneficiary_add" if valued or CMP.search(c) else None
    if has(r"confirm|fraudster", c):
        return "counterparty.confirmed_fraud"
    if has(r"first (?:ever )?(?:paid|payment|pay)|paid .{0,40}for the first time|first seen", c) or (has(r"\bpa(?:id|y)", c) and has(r"\bdays?\b", c) and not has(r"active|opened", c)):
        if has(r"\bdate\b", c) and not has(r"how many days|number of days|days (?:ago|since)", c): return "event.counterparty.first_seen"
        if has(r"\bdays?\b", c): return "counterparty.first_seen_days"
        if has(r"<miss>", c): return "event.counterparty.first_seen"
    if has(r"\bsim\b", c) and (mins or valued or CMP.search(c)):
        return "f.mins_since_sim_swap"
    if has(r"password|\breset\b", c):
        if mins and not has(r"\bmethod\b|\bhow the", c): return "f.mins_since_reset"
        if has(r"\bthis (?:event|password reset|reset)\b", c): return "event.method"
        return "f.last_reset_method" if valued or has(r"\bmethod\b", c) else None
    if has(LOGINW, c):
        if mins and not has(r"\bfail\w* to\b(?!.*log)", c):
            return "f.mins_since_fail" if has(FAILW, c) else "f.mins_since_login"
        if has(r"<q|<l|\btrue\b|\bfalse\b|work|succe|fail|<miss>", c): return "event.success"
    if has(r"\bdevices?\b", c) and not has(r"\bpayee\b", c):
        if mins: return "f.mins_since_device_change"
        chg = has(r"chang|moved|switch", c)
        if chg and has(r"\b(?:old|before the|moved from|previous device)\b", c): return "event.old_device_id"
        if chg and has(r"\bthis (?:event|device change)\b", c): return "event.new_device_id"
        if chg or has(r"\bnew device\b", c): return "f.new_device" if valued or has(r"\bis\b|equal|same", c) else None
        return "event.device_id" if valued or has("<v", c) else None
    if "outpay" in c and mins:
        return "f.mins_since_out"
    if mins and has(r"transfer|card|bill|cash|outpay|trcash", c) and has(LASTW + r"|\bsince\b|\bago\b", c):
        return UNDEF
    if has(r"percent|%", c):
        return "txn.amount_pct_of_monthly_avg"
    if has(r"\bhour\b|\bclock\b", c):
        return "txn.hour"
    if has(r"\bbalance\b|\bspend\b|\bleft in (?:the|their) account|\bavailable\b", c):
        return "account.balance"
    if has(r"\bmonthly\b|\b(?:per|a|each) month\b", c):
        return "event.customer.avg_monthly_out"
    if has(r"\bactiv|\binactiv|\bdormant|\bquiet|\bused (?:it|the account)", c):
        return "event.customer.last_active_days"
    if has(r"\bopened\b|\baccount(?:'s)? (?:age|is <(?:ge|le|gt|lt)|is \d)|\bage of the (?:customer's )?account|\bdays? old\b|\bopen for\b|\bexisted\b", c):
        return "event.customer.account_age_days"
    if has(r"\bcategor", c) and valued and not has(r"\bbill", c):
        return "event.merchant.category"
    if has(r"\bmerchant|\bshop\b|\bstore\b|\bsells?\b", c):
        if has(r"countr|abroad|based|located", c): return "event.merchant.country"
        if has(r"sells?|categor|kind|type", c): return "event.merchant.category"
        if valued or "<v" in c: return "event.merchant.id"
    if has(r"\bremittance\b|\bcame from\b", c) and has(r"country|from", c) and valued:
        return "event.source_country"
    if has(r"\bsalary\b", c) and has(r"who|paid|source|payer|employer", c) and valued:
        return "event.source"
    if has(r"\bcountr", c) and valued:
        return "event.merchant.country"
    if has(r"\blives? in\b", c) and valued:
        return "event.customer.home_geo"
    if has(r"\bhome\b|\busual (?:city|place|district|location|area|town|one)\b|\b(?:normally|usually) (?:lives?|is|are|stays?)\b|\bwhere (?:they|the customer) lives?\b", c):
        return "event.customer.home_geo" if valued and not has(r"\bwhether\b", c) or has("<v", c) and not has(r"<v:(?:true|false|\d)", c) and has(r"home.*<v|usual.*<v", c) else "txn.geo_is_home"
    if has(r"\bpayee|\brecipient|\bthe receiver|\bpaid\b|\bbeing paid\b", c) and not has(r"\bsalary\b", c):
        if has(r"\bbank\b", c) and valued | has("<v", c): return "event.counterparty.bank"
        if has(r"\bname[ds]?\b|\bcalled\b", c): return "event.counterparty.name"
        if has(NEWP, c) or has(r"\bnew\b|\bpaid\b.{0,40}\b(?:before|already|earlier|previously)\b|\b(?:before|already|previously) paid\b", c): return "counterparty.is_new"
        if has(r"\baccount\b", c) and (valued or "<v" in c): return "event.counterparty.account_id"
    if has(r"\bagent\b", c) and (valued or "<v" in c): return "event.agent_id"
    if has(r"\bbiller?\b|\bbill (?:is|was)\b|\b(?:kind|type|category) of bill|\bbill", c) and valued | ("<v" in c): return "event.biller_category"
    if has(r"\bverdict\b", c): return "event.verdict"
    if has(r"\bamount\b|\btaka\b|\bworth\b", c): return "event.amount"
    if has(r"\bcard\b", c) and has(r"\bused\b|\bsame card\b|\bthe card\b|\bcard (?:number|id|is)\b", c) and valued | ("<v" in c) and not has(r"online|point|pos\b", c): return "event.card_id"
    if has(r"\bage band\b|\baged?\b", c): return "event.customer.age_band"
    if has(r"\bsegment\b", c): return "event.customer.segment"
    if has(r"\brail\b", c): return "event.rail"
    if has(r"\b(?:how the card|entry mode)\b", c): return "event.entry_mode"
    if has(r"\b(?:type|kind) of (?:event|payment|transaction)\b|\bevent(?:'s)? type\b", c): return "event.type"
    if has(r"\b(?:made|place|city|district|location|where|came|comes|happen\w*|sent) (?:from|in|is|it|this|the|was|of|at)\b|\bplace\b|\blocation\b|\bcity\b", c) and (valued or "<v" in c): return "event.geo"
    if has(r"\bcustomer\b|\baccount\b", c) and (valued or "<v" in c):
        if not has(r"\b(?:customer|account)(?:'s)?(?: (?:own|id|number|itself))* (?:is|equals|<l)", c):
            ctx.notes.append("guess:" + c.strip())
        return "event.customer.id" if has(r"\bcustomer\b(?!'s (?:own )?account)", c) else "event.account_id"
    return None


GENERIC = {"event.amount", "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg", "event.geo",
           "event.memo", "event.customer.segment", "event.customer.age_band", "event.customer.account_age_days",
           "event.customer.last_active_days", "event.customer.avg_monthly_out", "event.customer.home_geo", "event.device_id"}
KINDRE = [(k, re.compile(r"\b" + p + r"\b")) for k, p in KINDS]
NEGV = r"\bnot equal to\b|\bsomething other than\b|\banything other than\b|\bother than\b|\bdiffer\w* from\b|\bdoes(?:n't| not) equal\b|\bis(?:n't| not) (?:exactly )?(?=<|true|false|the |an? )|\banyone (?:other than|but)\b"


def _type_of(c):
    """Kind named by 'it's a card payment ...' or 'a transfer of ...', else None."""
    m = re.search(r"(?:\b(?:it|this|that|event|payment|transaction|one)(?:'s| is| was)(?: being)?|^(?:for|on|any|by|about)?) ?(?:an?|any) ((?:mfs |mobile |card |bill |salary |incoming )?[\w-]+(?: payment| credit| swap| change| reset)?s?)\b", c)
    if not m:
        return None
    for k, p in KINDRE:
        if p.match(c, m.start(1)):
            return k
    return None


def _enum_leaf(c):
    """A published enum value said in plain words."""
    c = c.strip()
    op = "neq" if has(NEGV, c) else "eq"
    if has(r"\baged?\b|\byears? old\b|\bage band\b|<age", c):
        for v, _ in AGES:
            if f"<age:{v}>" in c:
                return {"fact": "event.customer.age_band", "op": op, "value": v}
    for v, p in RAILS:
        if has(r"\b" + p + r"\b", c):
            return {"fact": "event.rail", "op": op, "value": v}
    if has(r"\bonline\b", c) and not has(LOGINW, c):
        return {"fact": "event.entry_mode", "op": op, "value": "ONLINE"}
    if has(r"point[- ]of[- ]sale|\bpos\b", c):
        return {"fact": "event.entry_mode", "op": op, "value": "POS"}
    for v, p in SEGMENTS:
        if has(r"\b" + p + r"\b", c):
            return {"fact": "event.customer.segment", "op": op, "value": v}
    if has(r"\bverdict\b", c):
        for v, p in VERDICTS:
            if has(r"\b" + p + r"\b", c):
                return {"fact": "event.verdict", "op": op, "value": v}
    for v, p in KINDRE:
        if p.search(c) and len(c.split()) <= 14 and not has(r"\bminutes?\b|\bsince\b|\bago\b|\bnumber of\b|\blargest\b|\btotal\b|\blatest\b|\blast\b", c) and \
                has(r"(?:\b(?:is|was|being|for|as|other than|equal to|equals|another|of type|we have|are)\b|'s|^an?\b|^any\b)(?: (?!made|sent|going|being|from|to|over|no|record|without|since|after)[\w'-]+){0,4} ?(?:" + dict(KINDS)[v] + r")\b|^(?:" + dict(KINDS)[v] + r")$", c):
            return {"fact": "event.type", "op": op, "value": v}
    return None


def resolve(chunk, ctx, prev=None):
    """Leaf (or {"all": [type, leaf]}) for one clause, or None when it is incomplete."""
    c = " " + re.sub(r"\s+", " ", re.sub(r"[()—–]", " ", chunk)).strip() + " "
    s = c.strip()
    if s == "<true>" or "<true>" in s: return {"all": []}
    if "<false>" in s: return {"any": []}
    w, nc = _window(c)
    cmps = [(m.group(1), int(m.group(2)), m.start(), m.end()) for m in CMP.finditer(nc)]
    lst = re.search(r"<l(\d+)>", nc)
    # explicit value: equals ... / is the string ... / is 5
    ev = re.search(r"(?:\b(?:equals?|equal to|exactly|is|was|are|as|than|from|be|named|called|in|at|of|by|being|with|to|method|came|hour|shows|showed|reads)\b|'s|:) ?(?:exactly |still |now |just )?(?:an? |the )?(?:value |number |string |text |boolean |word |name |place |country |category |city |hour )*(<q\d+>|(?<![\w:-])-?\d+(?![\w:])|true\b|false\b|null\b)", nc)
    qs = re.findall(r"<q\d+>", nc)
    if not ev and len(qs) == 1:
        ev = re.search(r"(<q\d+>)", nc)
    probe = nc
    val = None
    if ev:
        raw = ev.group(1)
        val = ctx.quotes[int(raw[2:-1])] if raw.startswith("<q") else {"true": True, "false": False, "null": None}.get(raw) if raw[0] in "tfn" else int(raw)
        probe = nc[:ev.start(1)] + (f"<v:{raw}>" if not raw.startswith("<q") else raw) + nc[ev.end(1):]
    fact = None
    if w is not None:
        fact, cmps = _windowed(nc, w, cmps, ctx)
        if fact is None:
            base = _plain(probe, ctx)
            if base and base.startswith(("f.mins", "counterparty.mins")) and not cmps and not ev and not lst:
                return {"fact": base, "op": "lte", "value": w}
            fact = base if base and not base.startswith("event.") else UNDEF
            if fact is UNDEF:
                ctx.notes.append("window:" + s)
        if not cmps and fact == "f.dev_big_60m" and not (lst or ev or "<miss>" in nc):
            return None
    else:
        # minutes features said with an exact or compared number
        if lst and ctx.lists[int(lst.group(1))][2]:
            fact = ctx.lists[int(lst.group(1))][2]
        else:
            # enum words only count when no quoted value is being compared
            if not (lst or cmps or "<miss>" in c or (ev and not (isinstance(val, bool)))):
                e = _enum_leaf(c)
                p = _plain(probe, ctx)
                if e and (p is None or p in ("event.type", "event.rail", "event.entry_mode", "event.customer.segment", "event.customer.age_band", "event.verdict", "event.amount", "event.customer.id")
                          ) and not (e["fact"] == "event.type" and p in BOOL_FACTS):
                    return _with_facets(c, e, cmps)
            fact = _plain(probe, ctx)
            if fact in (None, "event.type") and "<miss>" not in c and not lst and not cmps:
                e = _enum_leaf(c)
                if e:
                    return e
    if prev == "f.mins_since_reset" and (qs or lst) and fact is None and has(r"\b(?:done|made|by|through|via|method|using|used|with)\b", c):
        fact = "f.last_reset_method"
    if fact is None and (cmps or lst) and prev and len(s.split()) <= 9:
        fact = prev                                    # "... and no more than 20000"
    if fact is None:
        if (cmps or lst or "<miss>" in c or (ev and has(r"equal|\bis\b", c))) and len(s.split()) >= 3:
            ctx.notes.append("fact:" + s)
            fact = UNDEF
        else:
            return None
    leaf = None
    if len(qs) > 1 or (lst and cmps) or len(re.findall(r"<l\d+>", nc)) > 1 or (cmps and qs):
        ctx.notes.append("crowded:" + s)
    if "<miss>" in nc:
        leaf = {"fact": fact, "op": "is_missing", "value": None}
    elif lst:
        op, vals, _ = ctx.lists[int(lst.group(1))]
        leaf = {"fact": fact, "op": op, "value": vals}
    elif cmps and fact not in BOOL_FACTS:
        leaf = {"fact": fact, "op": OPN[cmps[0][0]], "value": cmps[0][1]}
        if len(cmps) > 1:
            leaf = {"all": [{"fact": fact, "op": OPN[x[0]], "value": x[1]} for x in cmps]}
    elif fact in BOOL_FACTS:
        if ev and (not isinstance(val, str) or has(r"equal|string", c)):
            leaf = {"fact": fact, "op": "neq" if has(NEGV, nc) else "eq", "value": val}
        else:
            b = True
            if fact == "counterparty.is_new":
                b = has(NEWP, c) and not has(r"\b(?:not|n't|isn't|is not) (?:an? )?(?:brand[- ])?new\b|no longer new", c) or (has(r"\bnew\b", c) and not has(r"\bnot\b|n't", c))
            elif fact == "counterparty.confirmed_fraud":
                b = not has(r"\bnot\b|n't|\bnever\b|\bno\b", c)
            elif fact == "txn.geo_is_home":
                b = not has(r"\bnot\b|n't|\baway from\b|\boutside\b|\bother than\b|\bdifferent\b|\belsewhere\b|\bdiffers\b|\bsomewhere else\b", c)
            elif fact == "event.success":
                b = not has(FAILW, c)
            leaf = {"fact": fact, "op": "eq", "value": bool(b)}
    elif ev:
        leaf = {"fact": fact, "op": "neq" if has(NEGV, nc) else "eq", "value": val}
    if leaf is None:
        return None
    if w is None:
        return _with_facets(c, leaf, cmps)
    return leaf


def _with_facets(c, leaf, cmps):
    """One clause may say several conditions: 'an elderly customer sending 20000 Taka or more to a new payee'."""
    mine = {leaf["fact"]} if "fact" in leaf else {x["fact"] for x in leaf.get("all", [])}
    if mine & {UNDEF} or has(r"\bwhether\b", c):
        return leaf
    more, after = [], []

    def add(to, fact, val, op="eq"):
        if fact not in mine:
            mine.add(fact)
            to.append({"fact": fact, "op": op, "value": val})
    if mine & GENERIC or cmps:
        k = _type_of(c) or next((v for v, pt in KINDS if has(r"\b(?:by|in|as|through) (?:an? )?(?:" + pt + r")\b", c)), None)
        if k and (mine & GENERIC):
            add(more, "event.type", k)
    if not has(NEGV, c):
        for v, p in SEGMENTS:
            if has(r"\b(?:an? |by |from |the |for )(?:" + p + r")\b(?! (?:of|rail))", c) and (v != "GENERAL" or "segment" in c or "general customer" in c):
                add(more, "event.customer.segment", v)
        for v, p in RAILS:
            if has(r"\b" + p + r"\b", c):
                add(more, "event.rail", v)
        if has(r"\bonline\b", c):
            add(more, "event.entry_mode", "ONLINE")
        if has(r"\bpoint[- ]of[- ]sale\b", c):
            add(more, "event.entry_mode", "POS")
    for op, n, a, b in cmps:
        if has(r"^ taka\b(?! of (?:balance|what))", c[b:] if c[a:a + 1] == "<" else "") and not mine & {
                "event.amount", "account.balance", "event.customer.avg_monthly_out"} and not any(m.startswith("f.") for m in mine):
            add(after, "event.amount", n, OPN[op])
    if has(r"\bpayees?\b|\bsomeone\b", c) and has(r"never (?:been )?paid|never sent|\b(?:brand[- ])?new payee", c) and not any(m.startswith("f.") and not m.startswith("f.mins") for m in mine):
        add(after, "counterparty.is_new", True)
    if has(r"\baway from (?:the customer's |their )?(?:home|usual)", c):
        add(after, "txn.geo_is_home", False)
    parts = more + [leaf] + after
    return leaf if len(parts) == 1 else {"all": parts}


# ---------------------------------------------------------------- structure
# words that may introduce a clause without being a condition
HARMLESS = r"\b(?:" + GLUE + r"|transfers?|payments?|customers?|customer's|account|goes|going|sent|send|made|over|by|via|on|rail|looking|at|its|their|they|who|that's|meaning|means|namely|whose|where|someone|somebody|say|look|take|within|tonight|card)\b|[^\w<\s]"
MODIFIER = r"^(?:(?:and )?(?:not )?(?:counting|including|excluding|leaving|without|with) |this (?:one|event|payment|transaction|transfer|card payment|(?:mfs )?cash-out)[\w ]*(?:included|counted|too|counts|added)|(?:in|over|during|within|across) the |from the same|for the same|on the same|by the same|to the same|made (?:from|by|on|with)|both ends|which |whatever |no matter |all |all together|the current|each |every |as |true$|too$|together$)"
SPLIT = re.compile(r"(<(?:N|ANY|ALL|EITHER|BOTH)\d*>)|(\s*[;.,:]?\s*\b(?:and|or|but|plus|while|nor)\b(?:\s+(?:also|that|if|when|where|even|with|then|finally|lastly|last))*(?=[\s<]),?|\s*[;,:](?![\d-])|\.(?=\s|$)|\s[—–-]\s)")


def _tokens(t, ctx):
    raw, pos = [], 0
    for m in SPLIT.finditer(t):
        if t[pos:m.start()].strip():
            raw.append(["T", t[pos:m.start()].strip()])
        if m.group(1):
            mm = re.match(r"<([A-Z]+)(\d*)>", m.group(1))
            raw.append(["N"] if mm.group(1) == "N" else ["O", mm.group(1), int(mm.group(2) or 0)])
        else:
            s = m.group(2)
            kind = "or" if re.search(r"\b(?:or|nor)\b", s) else "and" if re.search(r"[a-z]", s) else "comma"
            raw.append(["S", kind, s])
        pos = m.end()
    if t[pos:].strip():
        raw.append(["T", t[pos:].strip()])

    toks, i, prev = [], 0, None
    while i < len(raw):
        if raw[i][0] != "T":
            toks.append(raw[i]); i += 1
            continue
        text, j, leaf = raw[i][1], i, None
        n0 = len(ctx.notes)
        # a modifier that trails the previous leaf: ", counting this one"
        if toks and toks[-1][0] == "S" and len(toks) > 1 and toks[-2][0] == "L" and re.match(MODIFIER, text):
            both = toks[-2][2] + " " + text
            l2 = resolve(both, ctx, None)
            alone = resolve(text, ctx, None)
            del ctx.notes[n0:]
            if l2 and not (alone and not re.match(r"^(?:and )?(?:not )?(?:counting|including|excluding|leaving|this [\w -]*(?:included|counted|too|counts|added))", text)):
                toks.pop(); toks[-1] = ["L", l2, both]
                i += 1
                continue
        while True:
            del ctx.notes[n0:]
            leaf = resolve(text, ctx, prev)
            # a number was found but not what it measures: maybe the clause goes on
            if leaf and leaf.get("fact") == UNDEF and len(ctx.notes) > n0:
                keep, more, k = list(ctx.notes), text, j
                while k + 2 < len(raw) and k < j + 6 and raw[k + 1][0] == "S" and raw[k + 2][0] == "T":
                    nxt = raw[k + 2][1]
                    alone = resolve(nxt, ctx)
                    if alone and alone.get("fact", UNDEF) != UNDEF and not re.match(MODIFIER, nxt):
                        break
                    more += " " + re.sub(r"[;:,.]", " ", raw[k + 1][2]) + " " + nxt
                    k += 2
                    del ctx.notes[n0:]
                    joined = resolve(more, ctx)
                    if joined and joined.get("fact", UNDEF) != UNDEF:
                        text, leaf, j, keep = more, joined, k, list(ctx.notes)
                        break
                ctx.notes[:] = keep
            if leaf is not None:
                break
            k = j + 1
            glue = ""
            while k < len(raw) and raw[k][0] == "S":
                glue += raw[k][2]; k += 1
            if k < len(raw) and raw[k][0] == "T" and k - j <= 3:
                text = text + (" " + re.sub(r"[;:,.]", " ", glue) + " ") + raw[k][1]
                j = k
            else:
                break
        if leaf is None:
            if len(re.sub(r"\b" + GLUE + r"\b|[^\w<]", "", re.sub(HARMLESS, "", raw[i][1]))) > 3:
                ctx.notes.append("unread:" + raw[i][1])
            i += 1
            continue
        first = leaf if "fact" in leaf else next((x for x in reversed(leaf.get("all") or []) if "fact" in x), None)
        prev = first["fact"] if first else None
        if j > i and len(re.sub(HARMLESS, "", raw[i][1]).split()) > 0:
            n1 = len(ctx.notes)
            rest = resolve(raw[j][1], ctx, None)
            del ctx.notes[n1:]
            if rest == leaf and not re.search(MODIFIER, raw[i][1]):
                ctx.notes.append("ignored:" + raw[i][1])
        toks.append(["L", leaf, text])
        i = j + 1
    # merge runs of separators and trim the ends
    out = []
    for tk in toks:
        if tk[0] == "S":
            if not out or out[-1][0] in "ON":
                continue
            if out[-1][0] == "S":
                a, b = out[-1], tk
                out[-1] = ["S", b[1] if b[1] != "comma" else a[1], a[2] + b[2]]
                continue
        out.append(tk)
    while out and out[-1][0] != "L":
        out.pop()
    # two adjacent operands with no connective between them
    fixed = []
    for tk in out:
        if fixed and fixed[-1][0] == "L" and tk[0] in "LON":
            fixed.append(["S", "comma", ","])
        fixed.append(tk)
    return fixed


def _parse(toks):
    n = len(toks)

    @lru_cache(None)
    def expr(i):
        """{end: (cost, tree)}"""
        res = {}

        def put(e, c, t):
            if e not in res or c < res[e][0]:
                res[e] = (c, t)
        if i >= n:
            return res
        tk = toks[i]
        if tk[0] == "L":
            put(i + 1, 0, tk[1])
        elif tk[0] == "N":
            for e, (c, t) in expr(i + 1).items():
                put(e, c, {"not": t})
            for conn in ("and", "or"):
                for e, (c, t, k) in lst(i + 1, conn, True).items():
                    if k > 1: put(e, c + 6, {"not": t})
        elif tk[0] == "O":
            kind, cnt = tk[1], tk[2]
            conn = "or" if kind in ("ANY", "EITHER") else "and"
            for (e, k), (c, t) in seq(i + 1, conn, kind in ("ANY", "ALL")).items():
                cost = c
                if kind == "BOTH": cost += 5 * abs(k - 2)
                if cnt: cost += 5 * abs(k - cnt)
                if k == 1: cost += 3
                if e < n and toks[e][0] == "S" and kind != "BOTH" and not cnt:
                    s = toks[e]
                    if s[1] == conn: cost += 1.5 if kind in ("ANY", "ALL") else 1
                    elif s[1] == "comma": cost += 1
                put(e, cost, t)
        return res

    @lru_cache(None)
    def item(i, conn, loose):
        res = dict(expr(i))
        if loose:     # an unannounced "A and B" inside a list of alternatives
            other = "and" if conn == "or" else "or"
            for (e, k), (c, t) in seq(i, other, False, True).items():
                if k > 1 and (e not in res or c + 4 < res[e][0]):
                    res[e] = (c + 4, t)
        return res

    @lru_cache(None)
    def seq(i, conn, loose, tight=False):
        """{(end, count): (cost, tree)} for a list whose last separator is `conn`."""
        out, state = {}, {}
        for e, (c, t) in item(i, conn, loose or not tight).items():
            state[(e, 1, "none")] = (c, (t,))
        while state:
            nxt = {}
            for (e, k, last), (c, ts) in state.items():
                fin = c + (2 if last == "comma" else 0)
                ts = tuple({repr(x): x for x in ts}.values())        # repr keeps 1 and True apart
                key = (e, k)
                if key not in out or fin < out[key][0]:
                    out[key] = (fin, ts[0] if len(ts) == 1 else {"all" if conn == "and" else "any": list(ts)})
                if e < n and toks[e][0] == "S":
                    s = toks[e]
                    if s[1] not in ("comma", conn) or (tight and re.search("[,;.:]", s[2])):
                        continue
                    # after ", and C" a plain comma should not go on with the same list
                    extra = 1.2 if last == conn and s[1] == "comma" else 0
                    for e2, (c2, t2) in item(e + 1, conn, loose or not tight).items():
                        kk = (e2, k + 1, s[1])
                        v = (c + c2 + extra, ts + (t2,))
                        if kk not in nxt or v[0] < nxt[kk][0]:
                            nxt[kk] = v
            state = nxt
        return out

    def lst(i, conn, tight):
        r = {}
        for (e, k), (c, t) in seq(i, conn, False, tight).items():
            if e not in r or c < r[e][0]:
                r[e] = (c, t, k)
        return r

    best = None
    for e, (c, t) in expr(0).items():
        if e == n and (best is None or c < best[0]): best = (c, t)
    for conn in ("and", "or"):
        for (e, k), (c, t) in seq(0, conn, False).items():
            c2 = c + (0.1 if k > 1 else 0)
            if e == n and (best is None or c2 < best[0]): best = (c2, t)
    return best


def compile_text(text):
    """-> (rule dict {when, then, stop}, confident, notes)"""
    ctx = Ctx()
    t = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"').replace(" ", " ")

    def q(m):
        s = text[m.start() + 1:m.end() - 1]
        ctx.quotes.append(s)
        return f"<q{len(ctx.quotes) - 1}>"
    t = re.sub(r'"[^"]*"', q, t)
    t = re.sub(r"\s+", " ", t.lower()).strip()
    t, out = _cut_outcome(t, ctx)
    t, ok = _condition_text(t)
    if not ok:
        ctx.notes.append("fragments")
    t = re.sub(FLUFF, " ", t)
    for pat, rep in CONST:
        t = re.sub(pat, rep, t)
    t = _kinds(t)
    t = re.sub(r"\b(?:is|are|was|being|be) (?:either )?(?:missing or (?:is )?null|null or missing|missing|absent or null)\b|\bmissing or null\b", " <miss> ", t)
    t = re.sub(r"\b(?:the |this )?customer (?:is|'s) (?:cashing out|taking cash out|withdrawing cash)(?: money)?(?: (?:through|at|via|with|from) (?:an? |the )?(?:mfs )?(?:agent|mfs))?", "it's an mfs cash-out", t)
    t = re.sub(r"\b(?:the |this )?customer (?:is|'s) (?:paying a bill)\b", "it's a bill payment", t)
    t = re.sub(r"\b(?:the |this )?customer (?:is|'s) (?:paying (?:by|with) (?:a |the |their )?card)\b", "it's a card payment", t)
    t = re.sub(r"\bpayment (?:made )?(?:by|with) (?:a )?card\b", "card payment", t)
    t = re.sub(r"\bpayment of a bill\b", "bill payment", t)
    t = re.sub(r"\bcity or district\b", "city", t)
    t = re.sub(r"\bwhether or not\b", "whether", t)
    t = _lists(t, ctx)
    for v, p in AGES:
        t = re.sub(r"(?<=aged )" + p + r"|(?<=age band )" + p + r"|(?<=age band is )" + p + r"|(?<=age is )" + p + r"|(?<=between )" + p + r"(?= years)|" + p.replace("at least 60", "60 years or more") + r"(?= years old)", f"<age:{v}>", t)
    t = _comparisons(t)
    t = re.sub(r"\s+", " ", t)
    for pat, name in OPENERS:
        def rep(m, name=name):
            g = next((x for x in m.groups() if x), None) if m.re.groups else None
            return f" <{name}{NUMWORD[g] if g else ''}> "
        t = re.sub(pat, rep, t)
    toks = _tokens(t, ctx)
    best = _parse(toks) if toks else None
    if best is None:
        ctx.notes.append("structure")
        leaves = [k[1] for k in toks if k[0] == "L"]
        when = {"all": leaves} if leaves else {"any": []}
    else:
        when = best[1]
        if best[0] >= 3:
            ctx.notes.append(f"structure-cost:{best[0]}")
    if out["decision"] != "DECLINE":
        out["freeze"] = False
    rule = {"when": when,
            "then": {"decision": out["decision"] or "APPROVE", "reason": out["reason"] or "NONE", "freeze": out["freeze"]},
            "stop": bool(out["stop"])}
    return rule, not ctx.notes, ctx.notes
