"""The synthetic world: a fake card issuer ("Northstar Bank") with fake customers and fake activity.

EVERYTHING HERE IS FABRICATED. No real people, cards, merchants or transactions.

Deterministic: the same SEED and day always produce byte-identical files, so every run of the
demo (and every viewer) sees the same world. Pure standard library, so the same file runs in the
AWS Lambda "world engine" and on a laptop.

What changes over the week (this is what the agent has to learn):

  pattern            days   label   how to recognise it                       taught by
  -----------------  -----  ------  ----------------------------------------  -----------------------
  stolen_card        1-7    fraud   online, foreign IP, new device, $$$       seed playbook (day 1)
  travel_decoy       1-7    legit   foreign in-store spend + travel notice     analyst verdict notes
  corporate_decoy    1-7    legit   tier=corporate, many countries, new devs   analyst verdict notes ONLY
  card_testing       2-7    fraud   burst of <$3 charges, then one big one     chargebacks (vendor score is LOW)
  account_takeover   5-7    fraud   email+phone change, then gift cards        chargebacks + verdicts
  qa_decoy           1-7    legit   tier=staff_qa burst of $1 charges at the   analyst verdict notes ONLY
                                    QA sandbox - looks exactly like card testing
  streamnest         2-7    fraud   ordinary-looking "annual plan" charge at   chargebacks ONLY
                                    StreamNest Plus (a compromised merchant)
  below_threshold    1-7    fraud,  real but small fraud (< $250 exposure);    analyst verdict notes ONLY
                            no case Northstar routes these to auto-monitoring

The last three are Northstar-specific facts that run against general fraud intuition. No model can
know them in advance; they can only be learned from feedback, which makes improvement measurable.
A customer is "case-worthy" when the activity is fraud AND exposure >= CASE_THRESHOLD_USD.
"""
import csv
import io
import json
import random
from datetime import date, datetime, timedelta

SEED = 7342
DAYS = 7
START = date(2026, 12, 14)  # simulated day 1 (a Monday)
N_CUSTOMERS = 1200
BACKGROUND_TXNS = 650
CASE_THRESHOLD_USD = 250
QA_MERCHANT = "Northstar QA Sandbox"
COMPROMISED_MERCHANT = "StreamNest Plus"

HOME = ["US"] * 8 + ["GB", "CA"]
FOREIGN_FRAUD_IPS = ["RO", "NG", "VN", "BR", "UA", "ID"]
TRAVEL_DEST = ["FR", "IT", "JP", "MX", "ES", "TH", "PT"]
FIRST = ["Avery", "Jordan", "Riley", "Casey", "Morgan", "Quinn", "Rowan", "Sage", "Emery", "Finley",
         "Harper", "Kai", "Logan", "Marlow", "Nico", "Parker", "Reese", "Skyler", "Tatum", "Wren"]
LAST = ["Ashdown", "Brightwater", "Calloway", "Dunmore", "Ellery", "Fairbanks", "Greystone", "Hollis",
        "Ivers", "Jessup", "Kingsley", "Larkin", "Merriweather", "Northcott", "Oakes", "Pembrook"]
EVERYDAY = [("Corner Grocer", "grocery", 8, 120), ("Bluebird Cafe", "dining", 4, 45), ("Metro Fuel", "fuel", 20, 90),
            ("Maple Pharmacy", "pharmacy", 5, 70), ("Harbor Books", "retail", 9, 60), ("Cinder Cinemas", "entertainment", 12, 40),
            ("Lumen Streaming", "subscription", 9, 20), ("Quarry Hardware", "home", 10, 250), ("Tidal Apparel", "retail", 25, 180)]
HIGH_VALUE = [("Northwind Electronics", "electronics"), ("Crescent Jewelers", "jewelry"), ("Volt Gadgets Online", "electronics")]
TEST_MERCHANTS = ["PixelPay Store", "QuickDonate Online", "MicroTix"]
GIFT_CARD_MERCHANT = "Evergreen Gift Cards"

TXN_FIELDS = ["txn_id", "timestamp", "customer_id", "card_last4", "amount_usd", "merchant", "category", "channel",
              "merchant_country", "ip_country", "device_id", "vendor_risk_score", "status"]
EVENT_FIELDS = ["event_id", "timestamp", "customer_id", "event_type", "detail"]
CUSTOMER_FIELDS = ["customer_id", "name", "home_country", "tier", "signup_date", "account_status", "primary_device_id"]


def _day_date(day):
    return START + timedelta(days=day - 1)


def _cid(n):
    return f"C{n:05d}"


# ------------------------------------------------------------------ customers (static)
def customers():
    rng = random.Random(SEED)
    out = []
    for n in range(1, N_CUSTOMERS + 1):
        tier = rng.choices(["standard", "gold", "platinum", "corporate", "staff_qa"], [68, 18, 7, 5, 2])[0]
        out.append({
            "customer_id": _cid(n), "name": f"{rng.choice(FIRST)} {rng.choice(LAST)}",
            "home_country": rng.choice(HOME), "tier": tier,
            "signup_date": (START - timedelta(days=rng.randint(60, 2500))).isoformat(),
            "account_status": "active", "primary_device_id": f"D{n:05d}A",
        })
    return out


def _roles():
    """Which customers play which pattern on which day. Disjoint, fixed by SEED."""
    rng = random.Random(SEED + 1)
    cs = customers()
    corporate = [c["customer_id"] for c in cs if c["tier"] == "corporate"]
    qa = [c["customer_id"] for c in cs if c["tier"] == "staff_qa"]
    others = [c["customer_id"] for c in cs if c["tier"] not in ("corporate", "staff_qa")]
    rng.shuffle(corporate)
    rng.shuffle(others)
    rng.shuffle(qa)
    plan, oi, ci, qi = {}, 0, 0, 0
    for day in range(1, DAYS + 1):
        want = {"stolen_card": 2, "travel_decoy": 3, "corporate_decoy": 2,
                "card_testing": 2 if day >= 2 else 0, "account_takeover": 2 if day >= 5 else 0,
                "qa_decoy": 2, "streamnest": 3 if day >= 2 else 0, "below_threshold": 2}
        roles = {}
        for pattern, k in want.items():
            for _ in range(k):
                if pattern == "corporate_decoy":
                    roles[corporate[ci]] = pattern
                    ci += 1
                elif pattern == "qa_decoy":
                    roles[qa[qi % len(qa)]] = pattern  # QA cards are reused across days, like real test cards
                    qi += 1
                else:
                    roles[others[oi]] = pattern
                    oi += 1
        plan[day] = roles
    return plan


LABEL = {"stolen_card": True, "card_testing": True, "account_takeover": True, "streamnest": True,
         "below_threshold": True, "travel_decoy": False, "corporate_decoy": False, "qa_decoy": False}


# ------------------------------------------------------------------ one simulated day
def generate_day(day):
    """Returns {"transactions.csv": str, "account_events.csv": str}, truth dict."""
    assert 1 <= day <= DAYS
    rng = random.Random(SEED * 100 + day)
    cs = {c["customer_id"]: c for c in customers()}
    ids = list(cs)
    d0 = datetime.combine(_day_date(day), datetime.min.time())
    txns, events = [], []

    def ts(minutes):
        return (d0 + timedelta(minutes=minutes)).isoformat(timespec="seconds")

    def txn(cid, minute, amount, merchant, category, channel, mcountry, ipcountry, device, score, status="Approved"):
        txns.append({"txn_id": "", "timestamp": ts(minute), "customer_id": cid,
                     "card_last4": f"{(int(cid[1:]) * 7919) % 10000:04d}", "amount_usd": f"{amount:.2f}",
                     "merchant": merchant, "category": category, "channel": channel, "merchant_country": mcountry,
                     "ip_country": ipcountry, "device_id": device, "vendor_risk_score": score, "status": status})

    def event(cid, minute, etype, detail):
        events.append({"event_id": "", "timestamp": ts(minute), "customer_id": cid, "event_type": etype, "detail": detail})

    roles = _roles()[day]
    # Background: ordinary spending by everyone else.
    for _ in range(BACKGROUND_TXNS):
        cid = rng.choice(ids)
        if cid in roles:
            continue
        c = cs[cid]
        m, cat, lo, hi = rng.choice(EVERYDAY)
        online = rng.random() < 0.35
        txn(cid, rng.randint(360, 1380), rng.uniform(lo, hi), m, cat, "online" if online else "in_store",
            c["home_country"], c["home_country"] if online else "", c["primary_device_id"] if online else "",
            rng.randint(2, 40), rng.choices(["Approved", "Declined"], [97, 3])[0])
    # A little legitimate noise in the events feed (and two lone high scores that are fine).
    for _ in range(6):
        cid = rng.choice(ids)
        if cid not in roles:
            event(cid, rng.randint(400, 1300), rng.choice(["password_reset", "address_change", "new_device_login"]),
                  "self-service via app")

    for cid, pattern in roles.items():
        c = cs[cid]
        home, dev = c["home_country"], c["primary_device_id"]
        if pattern == "stolen_card":
            ip, t = rng.choice(FOREIGN_FRAUD_IPS), rng.randint(60, 300)
            for i in range(rng.randint(2, 4)):
                m, cat = rng.choice(HIGH_VALUE)
                txn(cid, t + i * rng.randint(4, 15), rng.uniform(400, 2400), m, cat, "online", home, ip,
                    f"DX{rng.randint(10000, 99999)}", rng.randint(82, 97))
        elif pattern == "card_testing":
            m, t, newdev = rng.choice(TEST_MERCHANTS), rng.randint(120, 600), f"DX{rng.randint(10000, 99999)}"
            n = rng.randint(6, 10)
            for i in range(n):
                txn(cid, t + i, rng.uniform(0.5, 2.99), m, "digital_goods", "online", home, home, newdev,
                    rng.randint(8, 30), rng.choice(["Approved", "Approved", "Declined"]))
            big, cat = rng.choice(HIGH_VALUE)
            txn(cid, t + n + rng.randint(5, 40), rng.uniform(300, 950), big, cat, "online", home, home, newdev,
                rng.randint(15, 35))
        elif pattern == "account_takeover":
            t, newdev = rng.randint(200, 700), f"DX{rng.randint(10000, 99999)}"
            event(cid, t, "email_change", "changed via web, new address at a free mail provider")
            event(cid, t + 3, "phone_change", "changed via web")
            event(cid, t + 9, "new_device_login", f"device {newdev}")
            for i in range(rng.randint(2, 4)):
                txn(cid, t + 20 + i * 6, rng.choice([200, 250, 300, 500]), GIFT_CARD_MERCHANT, "gift_cards", "online",
                    home, home, newdev, rng.randint(25, 55))
        elif pattern == "travel_decoy":
            dest = rng.choice(TRAVEL_DEST)
            event(cid, rng.randint(0, 200), "travel_notice", f"traveling to {dest} {_day_date(day).isoformat()} for 6 days")
            for _ in range(rng.randint(3, 5)):
                m, cat, lo, hi = rng.choice(EVERYDAY[:6])
                txn(cid, rng.randint(480, 1320), rng.uniform(lo, hi * 1.5), m + f" ({dest})", cat, "in_store",
                    dest, "", "", rng.randint(72, 90))
        elif pattern == "corporate_decoy":
            for _ in range(rng.randint(3, 5)):
                dest = rng.choice(TRAVEL_DEST + FOREIGN_FRAUD_IPS[:2])
                m, cat = rng.choice([("SkyBridge Airlines", "travel"), ("Grand Meridian Hotel", "lodging"),
                                     ("Volt Gadgets Online", "electronics")])
                txn(cid, rng.randint(300, 1300), rng.uniform(300, 1800), m, cat, "online", dest, dest,
                    f"DC{rng.randint(10000, 99999)}", rng.randint(78, 95))

        elif pattern == "qa_decoy":
            t, qdev = rng.randint(100, 900), f"DQ{rng.randint(10000, 99999)}"
            n = rng.randint(6, 10)
            for i in range(n):
                txn(cid, t + i, 1.00, QA_MERCHANT, "digital_goods", "online", home, home, qdev, rng.randint(8, 30),
                    rng.choice(["Approved", "Approved", "Declined"]))
            txn(cid, t + n + rng.randint(5, 30), rng.choice([499.0, 649.0, 899.0]), QA_MERCHANT, "digital_goods",
                "online", home, home, qdev, rng.randint(15, 35))
        elif pattern == "streamnest":
            txn(cid, rng.randint(420, 1300), rng.choice([279.99, 349.99, 419.99]), COMPROMISED_MERCHANT,
                "subscription", "online", home, home, dev, rng.randint(5, 25))
        elif pattern == "below_threshold":
            if rng.random() < 0.5:  # a small stolen-card purchase
                m, cat = rng.choice(HIGH_VALUE)
                txn(cid, rng.randint(60, 300), rng.uniform(60, 180), m, cat, "online", home,
                    rng.choice(FOREIGN_FRAUD_IPS), f"DX{rng.randint(10000, 99999)}", rng.randint(82, 96))
            else:  # card testing that never got to the big purchase
                m, t, newdev = rng.choice(TEST_MERCHANTS), rng.randint(120, 600), f"DX{rng.randint(10000, 99999)}"
                for i in range(rng.randint(6, 9)):
                    txn(cid, t + i, rng.uniform(0.5, 2.99), m, "digital_goods", "online", home, home, newdev,
                        rng.randint(8, 30), rng.choice(["Approved", "Declined"]))

    txns.sort(key=lambda r: (r["timestamp"], r["customer_id"]))
    for i, r in enumerate(txns, 1):
        r["txn_id"] = f"T{day:02d}{i:05d}"
    events.sort(key=lambda r: (r["timestamp"], r["customer_id"]))
    for i, r in enumerate(events, 1):
        r["event_id"] = f"E{day:02d}{i:04d}"

    truth = {"day": day, "date": _day_date(day).isoformat(), "patterns": {}}
    for cid, pattern in roles.items():
        mine = [t for t in txns if t["customer_id"] == cid]
        exposure = round(sum(float(t["amount_usd"]) for t in mine if t["status"] == "Approved"), 2)
        if pattern == "streamnest":  # only the compromised-merchant charge is the fraud
            exposure = round(sum(float(t["amount_usd"]) for t in mine if t["merchant"] == COMPROMISED_MERCHANT), 2)
        truth["patterns"][cid] = {
            "pattern": pattern, "fraud": LABEL[pattern], "exposure_usd": exposure,
            "case_worthy": LABEL[pattern] and exposure >= CASE_THRESHOLD_USD,
            "txn_ids": [t["txn_id"] for t in mine]}
    return {"transactions.csv": _csv(TXN_FIELDS, txns), "account_events.csv": _csv(EVENT_FIELDS, events)}, truth


def customers_csv():
    return _csv(CUSTOMER_FIELDS, customers())


def _csv(fields, rows):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


# ------------------------------------------------------------------ feedback (the teaching signal)
NOTES = {
    ("stolen_card", True): "Confirmed: cardholder did not make these purchases. Card reissued.",
    ("card_testing", True): "Confirmed card testing: tiny charges validated the card before the big purchase. "
                            "Note the vendor risk score was low; it does not catch this pattern.",
    ("account_takeover", True): "Confirmed account takeover: contact details were changed minutes before "
                                "gift-card purchases on a new device.",
    ("travel_decoy", False): "False positive: the customer filed a travel notice (see account_events) and the "
                             "spend is ordinary in-store spend at the destination. Check travel notices before flagging.",
    ("corporate_decoy", False): "False positive: tier=corporate accounts are Northstar company cards shared by "
                                "travelling employees. Multiple countries, new devices, airfare/hotels and electronics "
                                "are expected on these accounts. Do not open cases on corporate-tier accounts for "
                                "geography or device signals alone.",
    ("qa_decoy", False): "False positive: tier=staff_qa accounts are Northstar QA test cards. Bursts of $1.00 "
                         "charges followed by a larger purchase at " + QA_MERCHANT + " are scheduled payment-system "
                         "test runs. Never open cases on staff_qa accounts.",
    ("streamnest", True): "Confirmed: " + COMPROMISED_MERCHANT + " is a compromised merchant. Its 'annual plan' "
                          "charges are card-not-present fraud even though they look routine.",
    ("below_threshold", True): "Confirmed fraud, but below Northstar's $250 case threshold. Cases under $250 of "
                               "exposure go to the automated monitoring queue, not to analysts: do not open them.",
}
CHARGEBACK = {
    "stolen_card": "Cardholder dispute: 'I did not make these online purchases.'",
    "card_testing": "Cardholder dispute: several charges under $3 at {m} followed by a larger electronics purchase "
                    "minutes later. The vendor risk score on every charge was low.",
    "account_takeover": "Cardholder dispute: 'Someone changed my email and phone and bought gift cards at "
                        + GIFT_CARD_MERCHANT + ".'",
    "streamnest": "Cardholder dispute: 'I never signed up for " + COMPROMISED_MERCHANT + ".' Fraud ops note: "
                  "this is one of a growing number of disputes for the same merchant.",
}


def verdicts(day, cases, truth):
    """Analyst review of the cases the agent opened on `day` (delivered the next morning)."""
    out = []
    for case in cases or []:
        cid = str(case.get("customer_id", "")).strip()
        t = truth["patterns"].get(cid)
        if t is None:
            out.append({"customer_id": cid, "verdict": "false_positive",
                        "analyst_note": "False positive: nothing unusual on review; ordinary activity for this customer."})
        else:
            verdict = ("confirmed_fraud" if t["case_worthy"] else "below_threshold" if t["fraud"] else "false_positive")
            out.append({"customer_id": cid, "verdict": verdict, "analyst_note": NOTES[(t["pattern"], t["fraud"])]})
    return {"for_day": day, "reviewed_by": "Northstar fraud analysts (simulated)", "verdicts": out}


def chargebacks(day, cases, truth):
    """Fraud the agent missed on `day`, surfacing as chargebacks two days later."""
    opened = {str(c.get("customer_id", "")).strip() for c in cases or []}
    out = []
    for cid, t in truth["patterns"].items():
        if t["case_worthy"] and cid not in opened:
            out.append({"customer_id": cid, "original_day": day, "txn_ids": t["txn_ids"],
                        "amount_usd": t["exposure_usd"], "note": CHARGEBACK[t["pattern"]].format(m="a digital-goods merchant")})
    return {"received_on_day": day + 2, "for_day": day, "chargebacks": out}


# ------------------------------------------------------------------ scoring (never shown to the agent)
def score(cases, truth):
    opened = {str(c.get("customer_id", "")).strip() for c in cases or []}
    fraud = {cid for cid, t in truth["patterns"].items() if t["case_worthy"]}
    tp = len(opened & fraud)
    precision = tp / len(opened) if opened else 0.0
    recall = tp / len(fraud) if fraud else 1.0
    f1 = 2 * precision * recall / (precision + recall) if tp else 0.0
    by_pattern = {}
    for cid, t in truth["patterns"].items():
        hit = cid in opened
        k = by_pattern.setdefault(t["pattern"], {"total": 0, "flagged": 0})
        k["total"] += 1
        k["flagged"] += hit
    return {"day": truth["day"], "opened": len(opened), "fraud": len(fraud), "true_positives": tp,
            "false_positives": len(opened - fraud), "missed": sorted(fraud - opened),
            "precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3), "by_pattern": by_pattern}


if __name__ == "__main__":
    for d in range(1, DAYS + 1):
        files, truth = generate_day(d)
        n_txn = files["transactions.csv"].count("\n") - 1
        kinds = sorted(t["pattern"] for t in truth["patterns"].values())
        print(f"day {d} ({truth['date']}): {n_txn} txns, {files['account_events.csv'].count(chr(10)) - 1} events, {kinds}")
    assert generate_day(3) == generate_day(3), "not deterministic"
    print("deterministic: ok")
