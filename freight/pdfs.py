"""Local PDF extraction. Pixel buffers and raw OCR never enter the model or cache."""
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import hmac
import json
import os
import re
import shutil
import subprocess

from PIL import ImageOps
import pypdfium2 as pdfium

from .domain import INVOICE, canonical, identifiers, name_key, topics

BLOCKED = re.compile(r"\b(?:mykad|kad pengenalan|identity card|national registration identity|kad pengenal|passport)\b", re.I)
TYPE = re.compile(
    r"(bill of lading|commercial invoice|packing list|customs declaration form\s*k[12]|delivery order|"
    r"permit for|^permit\b|arrival notice|roll notice|free time warning|hold notice)", re.I | re.M
)
KINDS = {"bill of lading": "BL", "commercial invoice": "INV", "packing list": "PL",
         "customs declaration form k1": "K1", "customs declaration form k2": "K2", "delivery order": "DO"}
NUMBER = r"[\d,]+(?:\.\d+)?"


def safe_file(root, name, max_size=25_000_000):
    if not isinstance(name, str) or Path(name).name != name:
        raise ValueError("PDF filename required")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,179}\.pdf", name, re.I):
        raise ValueError("Unsupported PDF filename")
    candidate = root / name
    if candidate.is_symlink() or not candidate.is_file() or candidate.stat().st_size > max_size:
        raise ValueError("PDF is missing or unsafe")
    with candidate.open("rb") as file:
        if file.read(5) != b"%PDF-":
            raise ValueError("Invalid PDF signature")
    return candidate


def pdf_text(path):
    with pdfium.PdfDocument(path) as doc:
        if len(doc) > 100:
            raise ValueError("PDF exceeds the page limit")
        for page in doc:
            text_page = page.get_textpage()
            text = text_page.get_text_bounded().replace("\r", "")
            text_page.close()
            yield text


def ocr(image, command):
    data = BytesIO()
    image.save(data, format="PNG")
    try:
        result = subprocess.run([command, "stdin", "stdout", "--psm", "6", "tsv"],
                                input=data.getvalue(), capture_output=True, timeout=12, check=True)
    except (OSError, subprocess.SubprocessError):
        return "", 0
    rows = {}
    for entry in result.stdout.decode(errors="replace").splitlines()[1:]:
        parts = entry.split("\t", 11)
        if len(parts) == 12 and parts[0] == "5" and parts[11].strip():
            rows.setdefault(tuple(parts[1:5]), []).append((int(parts[6]), int(parts[8]), parts[11], float(parts[10])))
    lines, confidence = [], []
    for words in rows.values():
        line, end = "", words[0][0]
        for start, width, word, score in words:
            line += ("   " if start - end > 40 else " ") + word
            end = start + width
            confidence.append(max(0, score))
        lines.append(line.strip())
    return "\n".join(lines), sum(confidence) / len(confidence) if confidence else 0


def scan_page(page, command):
    image = ImageOps.autocontrast(page.render(scale=1.65, grayscale=True).to_pil().convert("L"))
    text, score = ocr(image, command)
    if not TYPE.search(text[:400]) and not BLOCKED.search(text) and (score < 78 or len(text) < 95):
        variants = [(text, score)]
        for angle in (90, 270, 180):
            rotated, rate = ocr(image.rotate(angle, expand=True), command)
            variants.append((rotated, rate))
            if rate >= 78 and (TYPE.search(rotated[:400]) or BLOCKED.search(rotated)):
                break
        text, score = max(variants, key=lambda pair: (
            bool(TYPE.search(pair[0][:400]) or BLOCKED.search(pair[0])), pair[1] * min(len(pair[0]), 300)))
    return text, score


def document_fields(text, kind, key):
    fields = {}
    party = {"BL": r"SHIPPER\s{2,}CONSIGNEE[^\n]*\n[^\n]+?\s{2,}([^\n]+)",
             "INV": r"SELLER\s{2,}BUYER[^\n]*\n[^\n]+?\s{2,}([^\n]+)",
             "PL": r"CONSIGNEE[^\n]*\n([^\n]+)",
             "K1": r"IMPORTER[^\n]*\n([^\n]+)"}.get(kind)
    if party and (match := re.search(party, text, re.I)):
        normalized = name_key(re.split(r"\s{2,}", match[1].strip())[0])
        if len(normalized) > 3:
            fields["consignee"] = hmac.new(key, normalized.encode(), "sha256").hexdigest()
    total = re.search(rf"TOTAL:\s*({NUMBER})\s+cartons\b[^\n]*?gross\s+({NUMBER})\s*kg", text, re.I)
    if kind == "PL" and total:
        fields.update(packages=total[1], gross_kg=total[2])
    if kind == "BL":
        packed = re.search(rf"({NUMBER})\s+CARTONS\s+({NUMBER})\s*KGS?\b", text, re.I)
        if packed:
            fields.update(packages=packed[1], gross_kg=packed[2])
    if kind in {"K1", "K2"}:
        quantity = re.search(rf"HS CODE[^\n]*QUANTITY[^\n]*\n\s*\d{{8}}\s+[^\n]+?\s{{2,}}({NUMBER})\s*(?:\n|$)", text, re.I)
        if quantity:
            fields["units"] = quantity[1]
    if kind == "INV":
        lines = re.findall(rf"^\s*\S[^\n]*?\s{{2,}}({NUMBER})\s{{2,}}{NUMBER}\s{{2,}}{NUMBER}\s*$", text, re.M)
        if lines:
            fields["units"] = str(sum(int(value.replace(",", "")) for value in lines if "." not in value))
    return fields


def extract(path, command, key):
    pages = []
    with pdfium.PdfDocument(path) as doc:
        if len(doc) > 35:
            raise ValueError("Too many shipment PDF pages")
        for index, page in enumerate(doc, 1):
            text_page = page.get_textpage()
            raw = text_page.get_text_bounded().replace("\r", "")
            text_page.close()
            scanned = len(raw.strip()) < 35
            if scanned and command:
                raw, quality = scan_page(page, command)
            else:
                quality = 100 if not scanned else 0
            if BLOCKED.search(raw):
                pages.append({"page": index, "excluded": True, "scanned": scanned})
                continue
            title = TYPE.search(raw[:400])
            prefix = path.stem.split("_")[0]
            if prefix in {"BL", "INV", "PL", "K1", "K2", "DO", "PERMIT"}:
                kind = prefix
            elif title:
                label = " ".join(title[1].casefold().split())
                kind = KINDS.get(label, "PERMIT" if label.startswith("permit") else "NOTICE")
            else:
                continue
            if scanned and quality < 62:
                continue
            text = raw + " " + path.stem.replace("_", " ")
            jobs, bls, boxes = identifiers(text)
            invoices = {canonical(m.group()) for m in INVOICE.finditer(text)}
            pages.append({
                "page": index, "kind": kind, "scanned": scanned,
                "jobs": sorted(jobs), "bls": sorted(bls), "boxes": sorted(boxes),
                "invoices": sorted(invoices), "fields": document_fields(raw, kind, key),
                "topics": topics(raw) if kind == "NOTICE" else [],
            })
    return pages


def cached_extract(entry, command, key):
    path, digest = entry
    try:
        return path.name, {"sha": digest, "pages": extract(path, command, key)}
    except (OSError, ValueError, pdfium.PdfiumError):
        return path.name, None


def scan_folder(root, cache, key, ocr_enabled=True, workers=3):
    command = shutil.which(os.getenv("TESSERACT_CMD", "tesseract")) if ocr_enabled else None
    os.environ.setdefault("OMP_THREAD_LIMIT", "1")
    cached = {}
    if cache.is_file():
        try:
            cached = json.loads(cache.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            pass
    failures, built, todo = 0, {}, []
    for file in sorted(root.glob("*.pdf")):
        try:
            path = safe_file(root, file.name)
            digest = sha256(path.read_bytes() + key + str(bool(command)).encode() + b"extract-v4").hexdigest()
            if cached.get(file.name, {}).get("sha") == digest:
                built[file.name] = cached[file.name]
            else:
                todo.append((path, digest))
        except (OSError, ValueError):
            failures += 1
    if todo:
        with ProcessPoolExecutor(max_workers=max(1, min(workers, 6))) as pool:
            read = partial(cached_extract, command=command, key=key)
            for name, result in pool.map(read, todo, chunksize=2):
                if result is None:
                    failures += 1
                else:
                    built[name] = result
    cache.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = cache.with_suffix(".tmp")
    tmp.write_text(json.dumps(built), encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(cache)
    return {name: value["pages"] for name, value in built.items()}, failures, bool(command)
