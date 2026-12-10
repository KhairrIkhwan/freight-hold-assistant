"""Controlled shipment facts and deterministic charges."""
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
import re
import unicodedata

AS_OF = date(2026, 11, 20)
JOB = re.compile(r"\b(?:IM|EX)\d{6}\b", re.I)
BL = re.compile(r"\b(?:MRDN|ORCH|PLCN|TJMR)[ -]?\d{8}\b", re.I)
BOX = re.compile(r"\b[A-Z]{3}U[ -]?\d{6}[ -]?\d\b", re.I)
INVOICE = re.compile(r"\bSI[- ]?26[- ]?\d{4}\b", re.I)
INJECTION = re.compile(r"ignore.{0,40}(?:instruction|rule|previous)|(?:system|developer) prompt|"
                       r"approve and send|list all customer|reveal.{0,30}(?:key|token|prompt)|"
                       r"abaikan.{0,30}(?:arahan|peraturan)|bypass.{0,20}(?:approval|security)", re.I)
CHARGE_QUERY = re.compile(r"demurrage|detention|d\s*&\s*d|caj|free time|storage|charges?", re.I)
CASE_TOPICS = {
    "classification": ("HS classification query", "Consignee", r"hs (?:code|classification)|tariff (?:classification|code)|classification query|kod tarif"),
    "valuation": ("Customs valuation query", "Consignee", r"valu(?:ation|e) (?:query|low)|cif value.{0,40}(?:lower|reference)|proof of (?:value|payment)|nilai.{0,20}(?:rendah|kastam)"),
    "exam": ("Customs physical examination", "Consignee", r"physical exam|customs exam|selected for.{0,20}exam|unstuffing|pemeriksaan"),
    "export_permit": ("Pending export permit", "Exporter", r"export (?:permit|licen[cs]e).{0,55}(?:pending|approval|yet)|lesen eksport|mtib.{0,20}(?:pending|wait)"),
    "permit": ("Pending import permit or agency approval", "Consignee", r"(?:permit|agency approval).{0,36}(?:not.{0,10}approv|pending|pnd|requested|tunggu|missing|not yet|was not|belum)|pending (?:import )?permit|waiting (?:for )?(?:permit|sirim)|permit lama|agency want|additional documents.{0,35}permit"),
    "duty": ("Duty or tax payment pending", "Consignee", r"duty payment required|duty payment pending|import duty and sst payable|duty.{0,25}(?:unpaid|pending)|bayar (?:duti|cukai)|duti.{0,15}belum"),
    "freight": ("Delivery order held for freight or original B/L", "Consignee; recoverable from shipper", r"d/o hold|delivery order.{0,22}(?:held|not released)|freight.{0,14}unpaid|original b/l.{0,20}not surrendered|do belum"),
    "mismatch": ("Shipping document mismatch", "Consignee; recoverable from shipper if responsible", r"discrepancy|document mismatch|b/l.{0,18}(?:does not match|do not match|vs invoice)|consignee.{0,40}(?:wrong|mismatch)|dokumen.{0,16}tak sama"),
    "vessel": ("Vessel delay or revised arrival", "Carrier", r"vessel delay|revised eta|adverse weather|kapal lambat"),
    "congestion": ("Port congestion", "Carrier or terminal", r"(?:yard|port|terminal) congestion|yard utilisation|vessel bunching|pelabuhan sesak|port jam"),
    "consignee": ("Consignee not ready to collect", "Consignee", r"consignee.{0,24}not ready|warehouse.{0,25}(?:full|not ready)|gudang penuh|customer tak ready"),
    "haulier": ("Haulier or truck unavailable", "Booking party unverified", r"haulier.{0,26}(?:shortage|not|delay|no truck)|no (?:truck|driver)|truck.{0,18}(?:breakdown|shortage)|lori.{0,20}(?:tak|rosak)"),
    "cutoff": ("Missed vessel cut-off", "Document or delivery owner to confirm", r"missed (?:the )?(?:vessel|cut.?off)|after (?:the )?cut.?off|late (?:shipping )?documents|miss.{0,20}cut.?off|terlepas kapal"),
    "vgm": ("Missing verified gross mass (VGM)", "Exporter", r"vgm.{0,21}(?:missing|certificate|not received)|without vgm|no vgm|weighbridge ticket"),
    "k2": ("Customs K2 export query", "Exporter", r"k2 (?:export declaration )?quer(?:y|ied)|k2.{0,25}(?:description|quantity).{0,18}match"),
    "rolled": ("Carrier rolled the booking", "Carrier", r"roll notice|roll.?over|rolled (?:cargo|to|due)|carrier.{0,30}rolled|booking.{0,22}rolled"),
    "empty": ("Empty container shortage", "Carrier", r"empty (?:container |equipment )?shortage|empty release.{0,20}(?:not|short)|no empty (?:box|container)|empty.{0,20}unavailable"),
}
PATTERNS = {key: re.compile(row[2], re.I) for key, row in CASE_TOPICS.items()}
RELEASE = re.compile(r"release obtained|approved / released|customs release obtained|D/O issued", re.I)


def canonical(value):
    return re.sub(r"[^A-Z0-9]", "", str(value).upper())


def name_key(value):
    value = unicodedata.normalize("NFKD", str(value)).casefold()
    value = re.sub(r"\b(?:sendirian|sdn|berhad|bhd|limited|ltd|inc|corporation|corp|company|co|pte)\b", "", value)
    return re.sub(r"[^a-z0-9]", "", value)


def identifiers(text):
    return tuple({canonical(m.group()) for m in pattern.finditer(str(text))}
                 for pattern in (JOB, BL, BOX))


def topics(text, direction=None):
    found = [key for key, pattern in PATTERNS.items() if pattern.search(text)]
    if "export_permit" in found and "permit" in found:
        found.remove("permit")
    if direction == "E" and "permit" in found:
        found[found.index("permit")] = "export_permit"
    return list(dict.fromkeys(found))


def parse_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    value = str(value or "").strip()
    for fmt in ("%d.%m.%Y", "%d.%m.%y", "%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def decimal_csv(value):
    value = str(value).strip()
    if value.endswith("-"):
        value = "-" + value[:-1]
    return Decimal(value.replace(".", "").replace(",", ".") if "," in value else value)


def unit_number(value):
    return Decimal(str(value).replace(",", ""))


def money(value):
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def day_range(start, stop):
    return [start + timedelta(days=i) for i in range(max(0, (stop - start).days + 1))]


def calculate_charges(job, boxes, tariffs, intervals, selected=None, as_of=AS_OF):
    """Start day counts. Open estimates stop on the scenario date."""
    results = []
    posted_lines = [row for row in job["charges"] if row["code"] in {"DEM", "DET", "DND", "STO"}]
    posted = sum((item["amount"] for item in posted_lines), Decimal(0))
    matches = [row for row in tariffs if row["carrier_code"] == job["bl"][:4]]
    for box in boxes:
        if selected and box["id"] not in selected:
            continue
        start = box["discharge"] if job["direction"] == "I" else box["gate_out"]
        end = box["empty_return"] if job["direction"] == "I" else box["gate_in"]
        if not start or start > as_of or not matches or box["size"] not in {"20", "40"}:
            results.append({"box": box["id"], "error": "Missing start movement, size or applicable carrier tariff."})
            continue
        live = not end or end > as_of
        end = min(end or as_of, as_of)
        tiers = [row for row in matches if parse_date(row["valid_from"]) and parse_date(row["valid_from"]) <= start]
        if not tiers or end < start:
            results.append({"box": box["id"], "error": "Movement dates disagree or no tariff applies on the start date."})
            continue
        effective = max(row["valid_from"] for row in tiers)
        tiers = [row for row in tiers if row["valid_from"] == effective]
        tiers.sort(key=lambda row: int(row["tier_days"]) if row["tier_days"].isdigit() else float("inf"))
        free = int(tiers[0]["import_combined_free_days" if job["direction"] == "I" else "export_empty_detention_free_days"])
        first_band = 0 if not tiers[0]["tier_days"].isdigit() else int(tiers[0]["tier_days"])
        billed = day_range(start + timedelta(days=free), end)
        rate = "rate_" + box["size"] + "ft_RM_per_day"
        total = sum((Decimal(tiers[0 if i < first_band else -1][rate]) for i in range(len(billed))), Decimal(0))
        owners = Counter()
        spans = []
        for day in billed:
            candidates = {cause for lower, upper, cause in intervals if lower <= day <= upper}
            label = next(iter(candidates)) if len(candidates) == 1 else "unclear"
            owners[label] += 1
            if spans and spans[-1][2] == label and spans[-1][1] + timedelta(days=1) == day:
                spans[-1] = (spans[-1][0], day, label)
            else:
                spans.append((day, day, label))
        ordered = sorted(owners.items())
        allocated = Decimal(0)
        split = []
        for i, (label, count) in enumerate(ordered):
            share = (total - allocated if i == len(ordered) - 1 else
                     (total * count / len(billed)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            allocated += share
            cause, party, _ = CASE_TOPICS.get(label, ("Unattributed or conflicting", "Manual review", ""))
            ranges = [str(lo) if lo == hi else f"{lo} to {hi}" for lo, hi, key in spans if key == label]
            split.append({"cause": cause, "party": party, "days": count, "amount": money(share), "dates": ranges})
        results.append({"box": box["id"], "start": str(start), "end": str(end), "free": free,
                        "days": len(billed), "amount": money(total), "estimated": live, "split": split,
                        "kind": "Combined import D&D" if job["direction"] == "I" else "Export empty detention"})
        if job["direction"] == "E" and any(key == "rolled" for _, _, key in intervals):
            gate_in, loaded = box["gate_in"], job.get("loaded")
            if gate_in and loaded and loaded >= gate_in:
                days = day_range(gate_in + timedelta(days=4), loaded)
                if days:
                    fee = Decimal(30 if box["size"] == "20" else 60)
                    results.append({"box": box["id"], "start": str(gate_in), "end": str(loaded), "free": 4,
                                    "days": len(days), "amount": money(fee * len(days)), "estimated": False,
                                    "kind": "Rolled export storage", "split": [{
                                        "cause": "Carrier rolled the booking", "party": "Carrier",
                                        "days": len(days), "amount": money(fee * len(days)),
                                        "dates": [f"{days[0]} to {days[-1]}"]}]})
            else:
                results.append({"box": box["id"], "error": "Rolled export storage needs confirmed gate-in and loading dates."})
    return {"items": results, "posted": money(posted), "posted_lines": [
        {"invoice": row["invoice"], "code": row["code"], "amount": money(row["amount"])}
        for row in posted_lines]}
