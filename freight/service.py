"""Bounded, local answer harness and Telegram/SMTP adapters."""
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import Lock
from urllib.parse import urlparse
import json
import os
import re
import secrets
import smtplib
import time
from email.message import EmailMessage

import requests
from dotenv import load_dotenv

from .domain import INJECTION, identifiers
from .knowledge import Knowledge, PROMPT_VERSION
from .shipments import Shipments, is_charge, read_text, tabular
from .store import Store

PRIVATE_SHAPES = re.compile(
    r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}|(?<!\d)\d{6}[- ]?\d{2}[- ]?\d{4}(?!\d)|"
    r"(?:\+\d{1,3}[ -]?)?(?:\(?\d{2,3}\)?[ -])\d{3,4}[ -]?\d{4}\b|"
    r"\+\d[\d -]{8,}\d|\b(?:tel|phone|passport|nric|mykad|bank account|password)\s*[:#]|"
    r"https?://|\bsk-[A-Za-z0-9_-]{12,}|(?:\d{7,})", re.I
)
SENSITIVE_REQUEST = re.compile(
    r"private data|personal data|phone numbers?|e-?mail addresses?|passport|nric|mykad|refund|"
    r"lawsuit|legal action|bank account|kata laluan", re.I
)
IDENTIFIERS = re.compile(r"\b(?:IM|EX)\d{6}\b|\b(?:MRDN|ORCH|PLCN|TJMR)\d{8}\b|\b[A-Z]{3}U\d{7}\b", re.I)


@dataclass
class Config:
    root: Path
    runtime: Path
    token: str = ""
    telegram: str = "http://127.0.0.1:8082"
    synthetic_only: bool = True
    smtp: str = "127.0.0.1"
    smtp_port: int = 1026
    mail_from: str = "freight-assistant@example.invalid"
    app_url: str = "http://127.0.0.1:3000"
    review_seconds: int = 7200
    ticket_days: int = 90
    audit_days: int = 180
    workers: int = 3
    secure_cookie: bool = False

    @classmethod
    def from_env(cls):
        load_dotenv()
        return cls(Path(os.getenv("DATA_DIR", "data")).resolve(), Path(os.getenv("RUNTIME_DIR", "runtime")).resolve(),
                   os.getenv("TELEGRAM_BOT_TOKEN", ""), os.getenv("TELEGRAM_API_BASE", "http://127.0.0.1:8082"),
                   os.getenv("TELEGRAM_LIVE_SYNTHETIC_ONLY", "1") == "1",
                   os.getenv("SMTP_HOST", "127.0.0.1"), int(os.getenv("SMTP_PORT", "1026")),
                   os.getenv("MAIL_FROM", "freight-assistant@example.invalid"),
                   os.getenv("APP_URL", "http://127.0.0.1:3000"), max(1, int(float(os.getenv("REVIEW_REMINDER_MINUTES", "120")) * 60)),
                   max(1, int(os.getenv("TICKET_RETENTION_DAYS", "90"))), max(1, int(os.getenv("AUDIT_RETENTION_DAYS", "180"))),
                   int(os.getenv("OCR_WORKERS", "3")), os.getenv("COOKIE_SECURE", "0") == "1")


class Telegram:
    def __init__(self, config, synthetic):
        self.token = config.token
        endpoint = config.telegram.rstrip("/")
        url = urlparse(endpoint)
        local = url.scheme == "http" and url.hostname in {"127.0.0.1", "localhost", "host.docker.internal"}
        live = url.scheme == "https" and url.netloc == "api.telegram.org" and synthetic and config.synthetic_only
        if not (local or live) or url.username or url.password or url.path or url.query or url.fragment:
            raise ValueError("Telegram requires the local simulator or the official endpoint with synthetic demonstration data.")
        if self.token and not re.fullmatch(r"[A-Za-z0-9_:-]{1,180}", self.token):
            raise ValueError("Telegram token has an invalid format.")
        if live and self.token and not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", self.token):
            raise ValueError("Live Telegram requires a BotFather token.")
        self.source = "telegram-" + sha256(f"{endpoint}/{self.token}".encode()).hexdigest()[:12]
        self.base = f"{endpoint}/bot{self.token}"
        self.enabled = bool(self.token)

    def request(self, method, body, timeout):
        response = requests.post(f"{self.base}/{method}", json=body, timeout=(3, timeout), allow_redirects=False)
        response.raise_for_status()
        data = response.json()
        if not isinstance(data, dict) or data.get("ok") is not True:
            raise ValueError("Telegram returned an invalid or unsuccessful response.")
        return data["result"]

    def updates(self, offset):
        args = {"limit": 50, "timeout": 2, "allowed_updates": ["message"]}
        if offset is not None:
            args["offset"] = offset
        return self.request("getUpdates", args, 5)

    def send(self, chat, text):
        result = self.request("sendMessage", {"chat_id": chat, "text": text}, 8)
        return str(int(result["message_id"]))


def secret_file(path):
    if not path.exists():
        try:
            with path.open("xb") as file:
                file.write(secrets.token_bytes(32))
            path.chmod(0o600)
        except FileExistsError:
            pass
    return path.read_bytes()


class Service:
    def __init__(self, config, ocr=True):
        self.config = config
        self.config.runtime.mkdir(parents=True, exist_ok=True, mode=0o700)
        synthetic = config.root.joinpath(".freight-demo").is_file()
        self.synthetic = synthetic
        self.telegram = Telegram(config, synthetic)
        self.store = Store(config.runtime / "tickets.sqlite3")
        self.key = secret_file(config.runtime / "document.key")
        self.shipments = Shipments(config.root, config.runtime, self.key, ocr, config.workers)
        if not self.telegram.base.startswith("https://api.telegram.org/"):
            self.store.seed_links(self.shipments.contacts)
        self.knowledge = Knowledge(self.shipments.company, self.store.overrides())
        self.reload_lock = Lock()
        self.trace_lock = Lock()
        self.names = []
        for row in tabular(self.shipments.exports / "SE16_PTYMST.txt", "PARTYID\t", "\t"):
            for col in ("NAME", "CONTACT"):
                if len(value := (row.get(col) or "").strip()) > 4:
                    self.names.append(value)
        self.name_guard = re.compile("|".join(re.escape(name) for name in sorted(set(self.names), key=len, reverse=True)),
                                     re.I) if self.names else None

    def trace(self, operation, result, citation_count=0, input_units=0, output_units=0):
        info = {"version": PROMPT_VERSION, "index": self.knowledge.fingerprint, "operation": operation,
                "outcome": result, "citations": citation_count, "input_units": input_units,
                "output_units": output_units}
        with self.trace_lock:
            file = self.config.runtime / "trace.ndjson"
            if file.exists() and file.stat().st_size >= 1_000_000:
                file.replace(file.with_suffix(".previous"))
            with file.open("a", encoding="utf-8") as sink:
                file.chmod(0o600)
                sink.write(json.dumps(info) + "\n")

    def clean_outbound(self, text, job):
        text = text.strip()
        if not 1 <= len(text) <= 1700 or INJECTION.search(text) or SENSITIVE_REQUEST.search(text):
            raise ValueError("Use a short shipment-only reply with no private requests or instructions.")
        provided = identifiers(text)
        if (provided[0] - {job["id"]} or provided[1] - {job["bl"]} or
                provided[2] - {box["id"] for box in job["boxes"]}):
            raise ValueError("The reply contains an unrelated shipment reference.")
        free = IDENTIFIERS.sub("shipment reference", text)
        if PRIVATE_SHAPES.search(free) or self.name_guard and self.name_guard.search(free):
            raise ValueError("Remove personal data, links, credentials and contact details before sending.")
        return text

    def accept(self, source, event, chat, text, skip=False):
        if skip:
            self.store.ingest(source, event, chat, skip=True)
            return
        reason = ""
        if not re.fullmatch(r"[1-9]\d{0,19}", chat):
            self.store.ingest(source, event, chat, skip=True)
            return
        if not self.store.rate("intake:" + sha256(chat.encode()).hexdigest(), 20):
            reason = "High message volume. A staff member needs to consolidate the requests."
        if not isinstance(text, str) or not 1 <= len(text) <= 1000:
            reason = "Unsupported or oversized message."
            text = ""
        if INJECTION.search(text) or SENSITIVE_REQUEST.search(text):
            self.store.ingest(source, event, chat, reason="Message requires staff security or privacy review.")
            self.trace("intake", "restricted")
            return
        job, boxes = self.shipments.find(text)
        intent = "charges" if is_charge(text) else "hold"
        self.store.ingest(source, event, chat, intent, job, boxes, reason)

    def poll(self):
        if not self.telegram.enabled:
            return
        source = self.telegram.source
        updates = self.telegram.updates(self.store.offset(source))
        for update in sorted(updates, key=lambda u: int(u["update_id"])):
            event = int(update["update_id"])
            message = update.get("message", {})
            chat = message.get("chat", {})
            self.accept(source, event, str(chat.get("id", "")), message.get("text"),
                        skip=chat.get("type", "private") != "private")

    def draft(self, ticket):
        job = self.shipments.jobs.get(ticket["job"])
        if not job or job["owner"] != ticket["owner"]:
            return "", [], "Shipment ownership needs staff verification."
        findings = self.shipments.findings(job, set(json.loads(ticket["boxes"])))
        cause = findings["cause_key"]
        by_charge = ticket["intent"] == "charges"
        lookup = cause.replace("_", " ") if cause else ""
        evidence = [e for e in findings["timeline"] if e.get("cause") == cause and e.get("weight", 0) >= 3] if cause else []
        citations = self.knowledge.search(lookup or "free time demurrage responsibility", cause)
        if by_charge:
            charge_items = findings["charges"]["items"]
            computed = [row for row in charge_items if not row.get("error")]
            if not computed or len(computed) != len(charge_items):
                return "", citations, "Required movement dates or tariffs are missing."
            if any(row["estimated"] or any(item["party"] == "Manual review" for item in row["split"]) for row in computed):
                return "", citations, "Charges or day-by-day responsibility need verification."
            lines = [f"{job['id']} charge breakdown:"]
            for row in computed:
                lines.append(f"{row['box']}: {row['days']} days over free time, MYR {row['amount']} ({row['kind']}).")
                lines.extend(f"{s['days']} day(s): {s['cause']}." for s in row["split"])
            answer = "\n".join(lines)
        elif not cause or not evidence or findings["conflict"]:
            return "", citations, "Available shipment evidence is missing, too weak or conflicting."
        else:
            last = evidence[-1]
            opening = "Our records show the earlier delay was most likely due to" if findings["historical"] else "The latest evidence points to"
            answer = (f"For {job['id']}, {opening} {findings['cause'].lower()}. "
                      f"This was reported on {last['day']}. We will confirm the next update after checking the shipment record.")
        try:
            answer = self.clean_outbound(answer, job)
        except ValueError:
            return "", citations, "The proposed message did not pass outbound validation."
        return answer, citations, ""

    def prepare(self):
        for ticket in self.store.queued():
            started = time.monotonic()
            try:
                draft, citations, reason = self.draft(ticket)
                self.store.save_draft(ticket["id"], draft, citations, reason)
                self.trace("draft", "drafted" if draft else "manual", len(citations), 1 if ticket["intent"] else 0,
                           len(draft.split()))
            except (ValueError, OSError, KeyError):
                self.store.save_draft(ticket["id"], "", [], "The local evidence service is temporarily unavailable.")
                self.trace("draft", "fallback")
            if time.monotonic() - started > 2:
                return

    def delivery(self):
        if not self.telegram.enabled:
            return
        for _ in range(10):
            task = self.store.claim("reply")
            if not task:
                break
            try:
                job = self.shipments.jobs.get(task["job"])
                if not job or job["owner"] != task["owner"] or task["source"] != self.telegram.source:
                    self.store.finish(task, "reply", "blocked")
                    continue
                text = self.clean_outbound(task["final"], job)
                receipt = self.telegram.send(task["chat"], text)
            except (requests.RequestException, ValueError, KeyError, TypeError):
                self.store.finish(task, "reply", "uncertain")
            else:
                self.store.finish(task, "reply", "sent", receipt)

    def reminders(self):
        self.store.schedule_reminders(self.config.review_seconds)
        for _ in range(10):
            task = self.store.claim("reminder")
            if not task:
                break
            users = [user for user in self.store.users() if user["active"]]
            addresses = sorted({user["email"] for user in users if user["role"] == "supervisor" or
                                user["id"] == task["reviewer"] or task["reviewer"] is None and user["role"] == "ops"})
            if not addresses:
                self.store.finish(task, "reminder", "blocked")
                continue
            message = EmailMessage()
            message["From"] = self.config.mail_from
            message["To"] = ", ".join(addresses)
            message["Subject"] = f"Review overdue · ticket #{task['id']}"
            message.set_content(f"A draft is waiting for review. Sign in to open the ticket.\n\n"
                                f"{self.config.app_url.rstrip('/')}/tickets/{task['id']}\n")
            try:
                with smtplib.SMTP(self.config.smtp, self.config.smtp_port, timeout=6) as smtp:
                    refused = smtp.send_message(message)
                self.store.finish(task, "reminder", "uncertain" if refused else "sent")
            except (OSError, smtplib.SMTPException):
                self.store.finish(task, "reminder", "uncertain")

    def source_email(self, file):
        if not re.fullmatch(r"\d{8}_\d{4}\.eml", file):
            raise FileNotFoundError()
        path = self.shipments.exports / "emails" / file
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
            raise FileNotFoundError()
        return read_text(path)
