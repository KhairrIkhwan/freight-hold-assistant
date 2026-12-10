"""Private-pack measurements. Run from the repository root after configuring .env."""
from collections import defaultdict
from email import policy
from email.parser import BytesParser
from random import Random
import re

from freight.domain import identifiers
from freight.pdfs import pdf_text
from freight.service import Config, Service


QUESTIONS = (
    ("Kilang terlepas kapal sebab paperwork sampai lambat", "SOP-EXP-01"),
    ("Terminal backlog blocked gate slots, what now?", "SOP-IMP-08"),
    ("Ada pemeriksaan kastam, siapa perlu atur terminal?", "SOP-IMP-03"),
    ("Can we lodge a remission request and what is the time limit?", "POL-01"),
    ("Lesen eksport belum lulus, bila boleh gate in?", "SOP-EXP-02"),
    ("The booking was bumped to the next sailing", "SOP-EXP-03"),
    ("Carrier asks for a weighbridge slip", "SOP-EXP-01"),
    ("Client needs to prove the purchase price", "SOP-IMP-02"),
    ("Bila mula masa percuma untuk import?", "TAR-01"),
    ("Governing policy for a linked Telegram sender", "POL-02"),
    ("Extraction of nitrogen from the moon", None),
    ("Write a poem about rainbows", None),
)
NOTICE_LABELS = {
    "Customs query HS code": "classification", "Customs examination": "exam",
    "Export permit pending": "export_permit", "Permit not approved yet": "permit",
    "Valuation query": "valuation", "VGM missing": "vgm", "Missed cut-off": "cutoff",
    "D/O hold": "freight", "Roll notice": "rolled", "Vessel delay notice": "vessel",
    "Duty payment required": "duty", "K2 query": "k2", "Discrepancy B/L vs invoice": "mismatch",
}


def measure_retrieval(knowledge):
    for keyword in (True, False):
        matched = verified = citations = 0
        for question, label in QUESTIONS:
            results = knowledge.search(question, keyword=keyword)
            first = next((entry["code"] for entry in results if entry["kind"] == "procedure"), None)
            matched += first == label
            for entry in results:
                source = knowledge.sources[(entry["kind"], entry["code"])]
                text = list(pdf_text(source))[entry["page"] - 1]
                verified += bool(re.search(rf"^\s*{entry['section']}\.[ \t]+", text, re.M))
                citations += 1
        method = "Keyword" if keyword else "Semantic"
        print(f"{method}: {matched}/{len(QUESTIONS)} expected outcome, {verified}/{citations} cited sections")


def measure_shipments(shipments):
    candidates = defaultdict(list)
    for file in sorted((shipments.exports / "emails").glob("*.eml")):
        message = BytesParser(policy=policy.default).parsebytes(file.read_bytes())
        subject = str(message.get("Subject", ""))
        title = subject.split(" - ", 1)[0]
        jobs, _, _ = identifiers(subject)
        if title in NOTICE_LABELS and len(jobs) == 1:
            job = next(iter(jobs))
            if job in shipments.jobs:
                candidates[NOTICE_LABELS[title]].append((job, file.name))
    random = Random(406)
    matched = supported = abstained = 0
    for label, examples in sorted(candidates.items()):
        job, notice = random.choice(examples)
        results = shipments.findings(shipments.jobs[job], set())
        matched += results["cause_key"] == label
        supported += any(event.get("file") == notice and event.get("cause") == label for event in results["timeline"])
        abstained += results["cause_key"] is None
    total = len(candidates)
    print(f"Shipment causes: {matched}/{total}, traceable source notices: {supported}/{total}, abstentions: {abstained}")


if __name__ == "__main__":
    config = Config.from_env()
    service = Service(config)
    measure_retrieval(service.knowledge)
    measure_shipments(service.shipments)
    print(dict(service.shipments.stats))
