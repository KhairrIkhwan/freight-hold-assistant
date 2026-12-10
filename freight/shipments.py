"""Load the read-only exports and join mutually consistent shipment identifiers."""
from collections import Counter, defaultdict
import csv
from datetime import date, timedelta
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
import io
import re

from openpyxl import load_workbook

from .domain import (AS_OF, CASE_TOPICS, CHARGE_QUERY, INJECTION, RELEASE, calculate_charges,
                     canonical, decimal_csv, identifiers, name_key, parse_date, topics, unit_number)
from .pdfs import scan_folder

JOB_LINE = re.compile(r"^((?:EX|IM)\d{6})\s+([IE])\s+(.+?)\s+([A-Z]{4}\d{8})\s+(.+?)\s+(\d{2}\.\d{2}\.\d{4})\s+(\w+)\s*$")
LOADED = re.compile(r"(?:loaded|shipped)\s+(?:on\s+)?(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})", re.I)
DURATION = re.compile(r"(?:held|hold|blocked|delayed) for (\d{1,2}) (?:calendar )?days\b", re.I)
REPLY_PREFIX = re.compile(r"^(?:re|fw|fwd)\s*:", re.I)
PENDING_READ = {"QRY": "Customs reference shows queried", "SUB": "Declaration submitted", "APR": "Approval recorded",
                "PND": "Permit pending", "REJ": "Reference rejected", "HLD": "Reference on hold",
                "REL": "Customs reference shows released", "DUE": "Duty outstanding"}


def read_text(path):
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def tabular(path, header=None, separator=","):
    if not path.is_file():
        return []
    lines = read_text(path).splitlines()
    if header:
        lines = lines[next((i for i, line in enumerate(lines) if line.startswith(header)), len(lines)):]
    return list(csv.DictReader(io.StringIO("\n".join(lines)), delimiter=separator))


class Shipments:
    def __init__(self, root, runtime, key, ocr=True, workers=3):
        self.root = root
        self.exports = root / "exports"
        self.company = root / "company_files"
        self.jobs, self.box_index, self.bl_index, self.contacts = {}, defaultdict(set), defaultdict(set), {}
        self.stats = Counter()
        parties = defaultdict(set)
        full_party_names = defaultdict(set)
        for row in tabular(self.exports / "SE16_PTYMST.txt", "PARTYID\t", "\t"):
            if row.get("NAME") and row.get("PARTYID"):
                parties[name_key(row["NAME"])].add(row["PARTYID"])
                full_party_names[canonical(row["NAME"])].add(row["PARTYID"])
        for row in tabular(self.company / "telegram_contacts.csv"):
            if row.get("party_id") and row.get("chat_id", "").isdigit():
                self.contacts[row["chat_id"]] = row["party_id"]
                parties[name_key(row["company"])].add(row["party_id"])
                full_party_names[canonical(row["company"])].add(row["party_id"])
        self.parties = {party for group in parties.values() for party in group}
        for number, line in enumerate(read_text(self.exports / "LEGACY_JOB_LIST.txt").splitlines(), 1):
            match = JOB_LINE.match(line)
            if not match:
                continue
            ref, direction, customer, bl, _, scheduled, status = match.groups()
            clean = name_key(customer)
            owners = parties.get(clean) or ({pid for name, ids in parties.items() if name.startswith(clean)
                                            for pid in ids} if len(clean) >= 13 else set())
            if not owners and len(canonical(customer)) >= 14:
                owners = {pid for name, ids in full_party_names.items() if name.startswith(canonical(customer)) for pid in ids}
            self.jobs[ref] = {"id": ref, "direction": direction, "bl": bl, "date": parse_date(scheduled),
                              "status": status, "owner": next(iter(owners)) if len(owners) == 1 else None,
                              "line": number, "boxes": [], "charges": [], "events": [], "documents": []}
            self.bl_index[bl].add(ref)
        for line, row in enumerate(tabular(self.exports / "LEGACY_CONTAINER_LIST.csv", "JOB;", ";"), 3):
            if row.get("JOB") not in self.jobs:
                continue
            box = canonical(row["CNTR NO"])
            self.box_index[box].add(row["JOB"])
            data = {"id": box, "size": row["SZ"], "line": line}
            for key_name, col in (("discharge", "DISCH"), ("gate_out", "GATE OUT"),
                                  ("gate_in", "GATE IN"), ("empty_return", "EMPTY RTN")):
                data[key_name] = parse_date(row[col])
            self.jobs[row["JOB"]]["boxes"].append(data)
        for row in tabular(self.exports / "LEGACY_CHARGES.csv", "JOB;", ";"):
            if row.get("JOB") in self.jobs and row.get("AMOUNT") and row.get("CUR") == "MYR":
                self.jobs[row["JOB"]]["charges"].append({
                    "code": row["CODE"], "amount": decimal_csv(row["AMOUNT"]), "invoice": row["INVOICE"]})
        self.tariffs = tabular(self.exports / "REF_carrier_free_time_and_tariff.csv")
        self._load_refs()
        self._load_workbook()
        self._load_emails()
        pages, failed, available = scan_folder(self.exports / "documents", runtime / "documents.json", key, ocr, workers)
        self._link_documents(pages)
        self.stats.update(jobs=len(self.jobs), owners=sum(bool(j["owner"]) for j in self.jobs.values()),
                          containers=sum(len(j["boxes"]) for j in self.jobs.values()), pdfs=len(pages),
                          rejected_pdfs=failed, ocr_available=int(available))

    def _references(self, job_ids, bls, boxes, strict=False):
        if strict and (any(ref not in self.jobs for ref in job_ids) or
                       any(ref not in self.bl_index for ref in bls) or
                       any(ref not in self.box_index for ref in boxes)):
            return set()
        sets = [{ref} for ref in job_ids if ref in self.jobs]
        sets += [self.bl_index[ref] for ref in bls if ref in self.bl_index]
        sets += [self.box_index[ref] for ref in boxes if ref in self.box_index]
        return set.intersection(*sets) if sets else set()

    def find(self, text):
        refs = identifiers(text)
        jobs = self._references(*refs, strict=True)
        if len(jobs) != 1:
            return None, set()
        return self.jobs[next(iter(jobs))], refs[2]

    def _event(self, job, day, source, label, kind, cause=None, weight=0, file=None, duration=None):
        self.jobs[job]["events"].append({"day": day, "source": source, "label": label, "kind": kind,
                                         "cause": cause, "weight": weight, "file": file, "duration": duration})

    def _load_refs(self):
        for filename, fields in (("SE16_CUSREF.txt", ("SUBMITDT", "CUSSTATUS")),
                                 ("SE16_PRMMST.txt", ("APPLDT", "STATUS"))):
            for row in tabular(self.exports / filename, "JOBNO\t", "\t"):
                if (job := row.get("JOBNO")) not in self.jobs:
                    continue
                day, status = fields
                current = row.get(status)
                approved = parse_date(row.get("APPRDT"))
                event_date = approved or parse_date(row.get(day))
                if current in PENDING_READ:
                    self._event(job, event_date, f"{filename} {status}", PENDING_READ[current], "record")

    def _load_workbook(self):
        path = self.exports / "Ops_Tracker.xlsx"
        if not path.is_file():
            return
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in book:
                headers = None
                for i, row in enumerate(sheet.values, 1):
                    values = [str(value or "").strip() for value in row]
                    if any(re.fullmatch(r"job(?: no\.?)?", value, re.I) for value in values):
                        headers = [value.casefold() for value in values]
                        continue
                    if not headers or not values or canonical(values[0]) not in self.jobs:
                        continue
                    job = canonical(values[0])
                    remark = next((values[n] for n, label in enumerate(headers) if "remark" in label or label == "notes"), "")
                    if INJECTION.search(remark):
                        continue
                    for cause in topics(remark, self.jobs[job]["direction"]):
                        self._event(job, None, f"Ops_Tracker.xlsx · {sheet.title} row {i}",
                                    CASE_TOPICS[cause][0] + " mentioned in an undated remark", "hold", cause, 1)
        finally:
            book.close()

    def _load_emails(self):
        for path in sorted((self.exports / "emails").glob("*.eml")):
            if path.is_symlink() or path.stat().st_size > 2_000_000 or not re.fullmatch(r"\d{8}_\d{4}\.eml", path.name):
                continue
            try:
                msg = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
                subject = str(msg.get("Subject", ""))
                part = msg.get_body(preferencelist=("plain",))
                body = part.get_content() if part else ""
                if not isinstance(body, str):
                    continue
                body = re.split(r"\n(?:Best regards|Kind regards|Regards|Salam)[,\s]*\n", body, maxsplit=1, flags=re.I)[0]
                day = parsedate_to_datetime(str(msg["Date"])).date()
            except (TypeError, ValueError, LookupError, UnicodeError, OverflowError):
                continue
            if day > AS_OF or INJECTION.search(subject + "\n" + body):
                continue
            linked = self._references(*identifiers(subject + "\n" + body))
            if len(linked) != 1:
                if any(identifiers(subject + "\n" + body)):
                    self.stats["ambiguous_or_unlinked_emails"] += 1
                continue
            job = next(iter(linked))
            source = f"Email {path.name}"
            self.stats["linked_emails"] += 1
            if RELEASE.search(subject + "\n" + body) and not REPLY_PREFIX.search(subject):
                self._event(job, day, source, "Shipment release confirmed in email", "release", file=path.name)
                continue
            if subject.lower().startswith(("shipment advice", "pre-alert", "free time warning", "d&d charges", "urgent", "update please")):
                continue
            if (load := LOADED.search(body)) and (loaded := parse_date(load[1])) and loaded <= AS_OF:
                self.jobs[job]["loaded"] = loaded
            found = topics(subject + "\n" + body, self.jobs[job]["direction"])
            if "k2" in found and "mismatch" in found:
                found.remove("mismatch")
            if "classification" in found and "valuation" in found and re.search(r"valuation query|declared cif", subject + body, re.I):
                found.remove("classification")
            if not found:
                continue
            duration = DURATION.search(body)
            trusted_topic = topics(subject, self.jobs[job]["direction"])
            for cause in found:
                if trusted_topic and cause not in trusted_topic and cause in {"classification", "permit"}:
                    continue
                weight = 4 if cause in trusted_topic and not REPLY_PREFIX.search(subject) else 3
                self._event(job, day, source, CASE_TOPICS[cause][0] + " reported", "hold", cause, weight,
                            path.name, int(duration[1]) if duration else None)

    def _link_documents(self, pages):
        invoices = defaultdict(set)
        linked = []
        for file, records in pages.items():
            for page in records:
                if page.get("excluded"):
                    self.stats["excluded_id_pages"] += 1
                    continue
                ref = self._references(page["jobs"], page["bls"], page["boxes"])
                if len(ref) == 1:
                    for inv in page["invoices"]:
                        invoices[inv].update(ref)
                linked.append((file, page, ref))
        for file, page, targets in linked:
            if not targets and not any(page[k] for k in ("jobs", "bls", "boxes")):
                matches = [invoices[ref] for ref in page["invoices"] if invoices[ref]]
                targets = set.intersection(*matches) if matches else set()
            if len(targets) != 1:
                self.stats["unlinked_document_pages"] += 1
                continue
            job = next(iter(targets))
            self.jobs[job]["documents"].append({
                "file": file, "page": page["page"], "kind": page["kind"],
                "scan": page["scanned"], "fields": page["fields"],
            })
            self.stats["linked_document_pages"] += 1
            self.stats["linked_ocr_pages"] += page["scanned"]
            if page["kind"] == "NOTICE":
                for cause in page["topics"]:
                    self._event(job, None, f"{file} page {page['page']}", CASE_TOPICS[cause][0] + " mentioned in notice",
                                "hold", cause, 1)

    def findings(self, job, selected):
        holds = [event for event in job["events"] if event["cause"]]
        releases = [event["day"] for event in job["events"] if event["kind"] == "release" and event["day"]]
        last_release = max(releases, default=None)
        weights = defaultdict(float)
        for event in holds:
            if job["status"] in {"HLD", "QRY", "PND", "OPN"} and last_release and (
                not event["day"] or event["day"] <= last_release
            ):
                continue
            weights[event["cause"]] += event["weight"] if not weights[event["cause"]] else min(event["weight"], 1)
        ranking = sorted(weights, key=lambda value: (-weights[value], value))
        cause = ranking[0] if ranking and weights[ranking[0]] >= 3 else None
        conflict = bool(cause and len(ranking) > 1 and weights[ranking[1]] >= 3 and
                        weights[cause] - weights[ranking[1]] < 2)
        history = job["status"] in {"CLS", "REL", "SHP", "CMP"} or bool(last_release and cause is None)
        events = list(job["events"])
        for box in job["boxes"]:
            if selected and box["id"] not in selected:
                continue
            for key, label in (("discharge", "Discharged"), ("gate_out", "Gate-out"),
                               ("gate_in", "Gate-in"), ("empty_return", "Empty returned")):
                if box[key] and box[key] <= AS_OF:
                    events.append({"day": box[key], "source": f"LEGACY_CONTAINER_LIST.csv row {box['line']}",
                                   "label": f"{label} · {box['id']}", "kind": "movement"})
        timeline = sorted(events, key=lambda e: (e["day"] is None, e["day"] or date.max, e["source"]))
        timeline = [{**e, "day": str(e["day"]) if e["day"] else None} for e in timeline]
        intervals = []
        for label in weights or {event["cause"] for event in holds}:
            dates = sorted({e["day"] for e in holds if e["cause"] == label and e["day"] and e["weight"] >= 3})
            for start in dates:
                next_release = min((day for day in releases if day >= start), default=None)
                crosses_other = bool(next_release and any(e["cause"] != label and e["day"] and
                                     start < e["day"] <= next_release and e["weight"] >= 3 for e in holds))
                candidates = [e for e in holds if e["cause"] == label and e["day"] == start and e["duration"]]
                if candidates:
                    end = min(start + timedelta(days=min(e["duration"] for e in candidates) - 1), next_release or AS_OF)
                elif next_release and not crosses_other:
                    # Release day is available operational time under this attribution convention.
                    end = next_release - timedelta(days=1)
                else:
                    end = start
                if end >= start:
                    intervals.append((start, end, label))
        documents = job["documents"]
        diffs = []
        for key, label in (("consignee", "Consignee or importer"), ("gross_kg", "Gross weight"),
                           ("packages", "Package count"), ("units", "Goods quantity")):
            values = [(doc, doc["fields"][key]) for doc in documents if key in doc["fields"]]
            if job["direction"] == "E" and key == "consignee":
                values = [(doc, value) for doc, value in values if doc["kind"] in {"BL", "INV", "PL"}]
            # Prefer text originals; scan-only comparisons remain flagged for review.
            pairs = []
            for i, (first, a) in enumerate(values):
                for second, b in values[i + 1:]:
                    if first["kind"] == second["kind"]:
                        continue
                    if key == "consignee":
                        difference = a != b
                    else:
                        difference = abs(unit_number(a) - unit_number(b)) > (max(abs(unit_number(a)), abs(unit_number(b))) / 100 if key == "gross_kg" else 0)
                    if difference:
                        pairs.append((first, second))
            if pairs:
                pairs.sort(key=lambda pair: sum(doc["scan"] for doc in pair))
                a, b = pairs[0]
                diffs.append({"field": label, "ocr": a["scan"] or b["scan"], "sources": [
                    {"file": d["file"], "page": d["page"], "kind": d["kind"]} for d in (a, b)]})
        charges = calculate_charges(job, job["boxes"], self.tariffs, intervals, selected)
        return {
            "job": job["id"], "bl": job["bl"], "status": job["status"], "direction": job["direction"],
            "job_line": job["line"], "cause_key": cause if not conflict else None,
            "cause": CASE_TOPICS[cause][0] if cause and not conflict else None,
            "party": CASE_TOPICS[cause][1] if cause and not conflict else None,
            "conflict": conflict, "alternatives": [CASE_TOPICS[key][0] for key in ranking[:3]],
            "historical": history, "timeline": timeline, "diffs": diffs, "charges": charges,
            "documents": [{k: v for k, v in doc.items() if k != "fields"} for doc in documents],
        }


def is_charge(question):
    return bool(CHARGE_QUERY.search(question))
