"""Versioned, local retrieval over a closed privacy projection."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re

from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

from .domain import AS_OF, CASE_TOPICS, INJECTION, parse_date, topics
from .pdfs import pdf_text, safe_file
from .shipments import tabular

PROMPT_VERSION = "freight-grounded-v1"
# Reviewed summaries. The anchor must still occur in the cited section of the active document.
# New versions with changed wording need a developer-reviewed mapping before they can answer.
CARDS = (
    ("SOP-IMP-01", 3, 3, "classification", "classification query", "Submit the written reply within 3 working days", "Open the classification query the same working day. Request a product catalogue, photographs and composition or safety information. Reply within three working days."),
    ("SOP-IMP-02", 3, 3, "valuation", "valuation query", "Submit the valuation reply within 5 working days", "Request proof of the actual purchase price within one working day. Reconcile invoice, bank slip and contract, then submit the reply within five working days."),
    ("SOP-IMP-03", 3, 3, "exam", "physical examination", "Book the examination slot with the terminal on the same day", "Book a terminal inspection slot the same day. Arrange transport and a runner with the packing list, and record the seals before and after inspection."),
    ("SOP-IMP-04", 3, 3, "permit", "permit licence agency approval", "check its status every working day", "Check the HS permit reference. Explain the release restriction the same day, request the application reference and check its status every working day."),
    ("SOP-IMP-05", 3, 3, "duty", "duty tax payment", "Once funds are received", "Send the assessed duty and tax on the day of assessment. Once funded, pay before 3 pm for same-day processing and send the receipt."),
    ("SOP-IMP-06", 3, 3, "freight", "freight delivery order original bill", "Confirm whether a telex release or the original B/L is required", "Ask the line to confirm the amount and exact reason the delivery order is held. Verify the original B/L or telex release requirement."),
    ("SOP-IMP-07", 3, 2, "mismatch", "weight tolerance documents consignee variance", "A weight difference within 1 percent", "Treat a weight variation within one percent and punctuation differences in a company name as cosmetic."),
    ("SOP-IMP-07", 3, 3, "mismatch", "document mismatch amended invoice consignee quantity", "Request an amended B/L or invoice", "List the document and field for each difference. Request corrected papers the same day and amend the declaration after receiving them."),
    ("SOP-IMP-08", 3, 3, "vessel", "vessel revised late weather arrival", "A vessel delay creates no D&D because free time starts at discharge", "Update the ETA from the carrier and move declaration and transport bookings. The pre-discharge vessel delay creates no D&D under this procedure."),
    ("SOP-IMP-08", 3, 4, "congestion", "port terminal yard congested gate slots", "Rebook the earliest gate slot every morning", "Record the terminal notice and failed gate bookings. Rebook every morning and use the terminal notice for a supervisor-reviewed waiver claim."),
    ("SOP-IMP-09", 3, 3, "consignee", "consignee warehouse collection door readiness", "Warn the customer of the daily D&D rate", "Confirm the consignee’s earliest delivery date in writing and communicate the daily D&D rate. Offer off-dock storage for a delay longer than three days."),
    ("SOP-IMP-09", 3, 4, "haulier", "truck haulier trailer shortage driver", "Request a second approved haulier", "Request a second approved haulier the same day. Record cancellations and relay a new delivery slot after confirmation."),
    ("SOP-EXP-01", 3, 3, "cutoff", "missed cut off late paperwork vessel loading deadline", "ask the carrier for the next vessel", "Ask the carrier for the next vessel and new cut-off the same day. Tell the exporter the expected storage and detention before rebooking."),
    ("SOP-EXP-01", 3, 4, "vgm", "verified gross mass vgm weighbridge weight certificate", "Never estimate a VGM", "Request the weighbridge slip or calculation record. File the VGM at least 24 hours before cut-off. Use the exporter’s verified value."),
    ("SOP-EXP-02", 3, 3, "k2", "export customs k2 query declaration", "Answer the K2 query within 1 working day", "Answer the K2 query within one working day. Check value and HS code against the invoice and hold the gate-in booking until approval."),
    ("SOP-EXP-02", 3, 4, "export_permit", "export licence permit controlled gate in", "Do not gate in controlled goods without the licence", "Request the exporter’s licence application reference and follow up daily. Hold gate-in pending the required export licence."),
    ("SOP-EXP-03", 3, 3, "rolled", "carrier rollover rolled booking ship bumped next sailing", "Claim port storage from the carrier within 14 days", "Get the carrier’s roll notice in writing. Confirm the new vessel and departure, and claim port storage within 14 days when the carrier made the decision."),
    ("SOP-EXP-03", 3, 4, "empty", "empty equipment container depot shortage release", "Ask the carrier for another depot or release date", "Ask the carrier for another depot or release date the same day. Record failed pickups and notify the exporter if cut-off is at risk."),
    ("TAR-01", 3, 1, "tariff", "demurrage detention tariff start free time discharge empty pickup", "starts on the day of discharge", "Import combined free time starts on discharge day. Export empty detention starts on empty pick-up day."),
    ("TAR-01", 3, 3, "tariff", "daily rates tariff tiers amount carrier", "Tiers are applied in order, per container", "Apply the daily tariff tiers in order for each container."),
    ("TAR-01", 3, 4, "storage", "rolled export port storage free days", "After 4 free days", "Rolled-export port storage has four free days. The daily rates thereafter are RM30 for 20 ft and RM60 for 40 ft."),
    ("POL-01", 2, 2, "allocation", "d&d chargeable days responsibility split allocate calculation cause party", "total amount multiplied by the days caused", "Allocate the total in proportion to the number of chargeable days attributable to each cause."),
    ("POL-01", 2, 3, "allocation", "who pays tariff liability responsibility consignee shipper carrier", "Paid by", "Check the policy’s payer table for the documented cause. Congestion is claimed from the carrier or terminal, while carrier roll-over is claimed from the carrier."),
    ("POL-01", 2, 4, "waiver", "waiver waive refund deadline remission", "within 14 days of the invoice", "Only a supervisor may agree or request a waiver. The request must reach the carrier within 14 days of the invoice."),
    ("POL-01", 2, 5, "dispute", "disputed invoice complaint acknowledgment written finding", "Acknowledge a disputed invoice within 1 working day", "Acknowledge the dispute within one working day. Give a written finding with evidence within five working days."),
    ("POL-02", 4, 1, "verification", "telegram verified sender account owns shipment privacy", "sender linked to the customer that owns the shipment", "Provide shipment details only to a verified chat for the owning customer. An unverified sender should contact their account handler."),
    ("POL-02", 4, 2, "review", "approval approver review staff before sending communication", "approved by a staff member", "A staff member verifies facts against sources and approves every customer reply before transmission."),
    ("POL-02", 4, 4, "review", "draft approval reminders reviewer supervisor 2 hours", "reviewed within 2 hours", "Review drafted replies within two hours. After that, email the reviewer and supervisor."),
    ("GDE-01", 1, 1, "checklist", "import checklist shipment documents bill packing invoice declaration", "Bill of lading, commercial invoice, packing list", "For imports, collect the B/L, invoice, packing list and import declaration. Obtain the delivery order before collection."),
    ("GDE-01", 1, 3, "export_checklist", "export checklist booking invoice declaration freight documents", "Booking confirmation, commercial invoice, packing list", "For exports, collect the booking confirmation, invoice, packing list, export declaration and VGM."),
)
ALIASES = {
    "classification": r"hs\b|classif|kod tarif|catalogue|composition",
    "valuation": r"valuation|declared pric|prove.{0,12}price|nilai|purchase price",
    "exam": r"examin|inspection|pemeriksaan|unstuff",
    "permit": r"permit|agency approval|lesen|sijil",
    "duty": r"\bduty\b|\bduti\b|\btax\b|cukai|sst",
    "freight": r"delivery order|telex|original b/l|\bd/o\b|ocean freight",
    "mismatch": r"mismatch|different weight|disagree|tak sama|consignee name|variance|punctuation",
    "vessel": r"adverse weather|kapal lambat|revised eta|late arrival|vessel delay|berthing late",
    "congestion": r"congestion|pelabuhan sesak|gate slots?|yard jam|terminal backlog",
    "consignee": r"warehouse full|gudang penuh|consignee.{0,14}ready|no room.{0,14}warehouse",
    "haulier": r"haulier|trailer|\blori\b|truck|no driver",
    "cutoff": r"cut[ -]?off|miss.{0,12}ship|deadline.{0,20}(?:vessel|document)|terlepas kapal",
    "vgm": r"vgm|weighbridge|gross mass",
    "k2": r"\bk2\b",
    "rolled": r"roll(?:ed|over| over)|bumped|pushed.{0,20}sailing",
    "empty": r"empty (?:container|box|equipment)|depot|kontena kosong",
    "tariff": r"free time|discharge|tier|tariff|demurrage|detention|masa percuma",
    "storage": r"storage|storan",
    "allocation": r"who pays|liable|responsib|split|chargeable|bayar caj",
    "waiver": r"waiv|remission|pengecualian",
    "dispute": r"disput|complaint|pertikaian",
    "verification": r"verif|linked|telegram|privac|pengesahan",
    "review": r"approv|review|reminder|kelulusan",
    "checklist": r"checklist|senarai semak|documents.{0,8}(?:needed|required)",
}


@dataclass(frozen=True)
class Entry:
    kind: str
    code: str
    section: int
    page: int
    topic: str
    text: str
    keywords: str
    file: str
    version: int = 0

    def citation(self):
        return {k: getattr(self, k) for k in ("kind", "code", "section", "page", "topic", "text", "file", "version")}


def sections(path):
    for page, text in enumerate(pdf_text(path), 1):
        parts = list(re.finditer(r"^\s*(\d{1,2})\.[ \t]+[A-Z][^\n]*$", text, re.M))
        for i, part in enumerate(parts):
            stop = parts[i + 1].start() if i + 1 < len(parts) else len(text)
            yield int(part[1]), page, " ".join(text[part.start():stop].split())


def historical_outcome(text):
    if re.search(r"not recorded|unknown|tidak direkod", text, re.I):
        return "Outcome not recorded. Confirm the current procedure before acting."
    if re.search(r"bad practice|without approval|should not|did not|verbal only|missed", text, re.I):
        return "The record includes an exception or incomplete practice. It is unsuitable as operational guidance."
    if re.search(r"released|cleared|approved|accepted|dilepaskan|lulus", text, re.I):
        return "The case records a release or approval. Its outcome does not determine the current shipment."
    return "The record is historical. Verify its outcome and any gaps against the original case."


def query_features(text, hint=None):
    if INJECTION.search(text):
        return []
    features = set(topics(text))
    features.update(key for key, pattern in ALIASES.items() if re.search(pattern, text, re.I))
    if "permit" in features and re.search(r"export|eksport|outbound|\bk2\b", text, re.I):
        features.discard("permit")
        features.add("export_permit")
    if "checklist" in features and re.search(r"export|eksport|outbound", text, re.I):
        features.discard("checklist")
        features.add("export_checklist")
    if hint:
        features.add(hint)
    return sorted(features)


class Knowledge:
    def __init__(self, company, overrides=None):
        self.procedures = company / "procedures"
        self.cases = company / "closed_cases"
        self.entries = []
        self.sources = {}
        self.unmapped = []
        active = {}
        for row in tabular(self.procedures / "PROCEDURE_REGISTER.csv"):
            effective = parse_date(row["effective_date"])
            version = int(row["version"])
            if row["status"].casefold() == "current" and effective and effective <= AS_OF:
                if row["doc_code"] not in active or active[row["doc_code"]][0] < version:
                    active[row["doc_code"]] = (version, self.procedures, row["file"])
        for code, record in (overrides or {}).items():
            nominal = active.get(code, (0, None, None))[0]
            if record["version"] > nominal:
                active[code] = (record["version"], Path(record["root"]), record["file"])
        for code, (version, root, file) in active.items():
            try:
                source = safe_file(root, file)
                rows = list(sections(source))
            except (OSError, ValueError):
                self.unmapped.append(code)
                continue
            seen = False
            for doc, expected, section, topic, keywords, anchor, text in CARDS:
                if doc != code or expected != version:
                    continue
                match = next((page for number, page, body in rows if number == section and
                              anchor.casefold() in body.casefold()), None)
                if match:
                    seen = True
                    self.entries.append(Entry("procedure", code, section, match, topic, text, keywords, file, version))
                    self.sources[("procedure", code)] = source
            if not seen:
                self.unmapped.append(code)
        for row in tabular(self.cases / "CASE_INDEX.csv"):
            code = row.get("case_id", "")
            if not re.fullmatch(r"CC-20\d{2}-\d{3}", code):
                continue
            try:
                source = safe_file(self.cases, row["file"])
                parsed = {number: (page, body) for number, page, body in sections(source)}
            except (OSError, ValueError):
                continue
            if 3 not in parsed:
                continue
            page, cause = parsed[3]
            found = re.sub(r"Fictional document for a training exercise.*", "", cause)
            found_topics = topics(found, row["direction"][:1]) or query_features(found)
            for topic in found_topics:
                if topic not in CASE_TOPICS:
                    continue
                label = CASE_TOPICS[topic][0]
                self.entries.append(Entry("case", code, 3, page, topic,
                                          f"Historical cause recorded: {label.lower()}.", label.lower(), row["file"]))
                if 5 in parsed:
                    out_page, body = parsed[5]
                    self.entries.append(Entry("case", code, 5, out_page, topic, historical_outcome(body),
                                              label.lower(), row["file"]))
                self.sources[("case", code)] = source
        corpus = [self.model_text(entry) for entry in self.entries]
        self.vectorizer, self.reducer, self.vectors = None, None, None
        if len(corpus) >= 3:
            self.vectorizer = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True)
            matrix = self.vectorizer.fit_transform(corpus)
            self.reducer = TruncatedSVD(n_components=min(24, matrix.shape[0] - 1, matrix.shape[1] - 1), random_state=15)
            self.vectors = normalize(self.reducer.fit_transform(matrix))
        self.words = set(re.findall(r"[a-z]{2,}", " ".join(e.keywords for e in self.entries).lower()))
        self.fingerprint = sha256("\n".join(corpus).encode()).hexdigest()[:12]

    @staticmethod
    def model_text(entry):
        return f"{entry.topic} {entry.topic} {entry.keywords} {entry.text}"

    def search(self, question, hint=None, keyword=False):
        if INJECTION.search(question):
            return []
        features = query_features(question[:1000], hint)
        if not keyword and not features:
            return []
        if not self.entries or self.vectors is None:
            return []
        qwords = set(re.findall(r"[a-z]{2,}", question.lower())) & self.words if keyword else set()
        if keyword and not qwords:
            return []
        reduced = normalize(self.reducer.transform(self.vectorizer.transform([" ".join(features)])))[0]
        sims = self.vectors @ reduced
        ranked = []
        for i, entry in enumerate(self.entries):
            concept_overlap = entry.topic in features
            if keyword:
                rank = len(set(re.findall(r"[a-z]{2,}", entry.keywords)) & qwords)
            else:
                rank = float(sims[i]) + 2 * concept_overlap + 2.5 * (entry.topic == hint)
            if rank >= (1 if keyword else 0.48) and (keyword or concept_overlap or len(features) == 1):
                ranked.append((rank, entry))
        ranked.sort(key=lambda pair: (-pair[0], pair[1].code, pair[1].section))
        selected = []
        for kind, limit in (("procedure", 2), ("case", 2)):
            group = [entry for _, entry in ranked if entry.kind == kind and (kind != "case" or entry.section == 3)][:limit]
            selected.extend(group)
            if kind == "case":
                for case in group:
                    outcome = next((e for e in self.entries if e.code == case.code and e.section == 5), None)
                    if outcome:
                        selected.append(outcome)
        return [e.citation() for e in selected]
