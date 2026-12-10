"""Synthetic data and loopback-only channel tools for a reproducible demonstration."""
from html import escape
from pathlib import Path
from threading import Lock
import json

from aiosmtpd.controller import Controller
from flask import Flask, abort, jsonify, redirect, request
from reportlab.pdfgen.canvas import Canvas
from waitress import serve


def write(root, key, lines):
    path = root / key
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(lines, encoding="utf-8")


def pdf(root, name, lines):
    canvas = Canvas(str(root / name), pageCompression=1)
    t = canvas.beginText(48, 790)
    for line in lines:
        t.textLine(line)
    canvas.drawText(t)
    canvas.save()


def make_data(root):
    exports, company = root / "exports", root / "company_files"
    if root.exists() and any(root.iterdir()):
        raise ValueError("Set DATA_DIR to an empty directory when creating demonstration records.")
    write(root, ".freight-demo", "independently generated training fixtures\n")
    write(exports, "LEGACY_JOB_LIST.txt",
          "JOB NO    T CUSTOMER                 BL NO             VESSEL         ETA/ETD    STAT\n"
          "IM260901 I Training Components    MRDN26999901     DEMO STAR      12.11.2026 HLD\n"
          "EX260902 E Training Paperworks    PLCN26999902     DEMO WAVE      18.11.2026 HLD\n"
          "IM260903 I Training Components    MRDN26999903     DEMO SUN       05.11.2026 CLS\n")
    write(exports, "LEGACY_CONTAINER_LIST.csv",
          "CONTAINER MOVEMENT;;;;;;;;\nJOB;CNTR NO;SZ;TY;SEAL;DISCH;GATE OUT;GATE IN;EMPTY RTN\n"
          "IM260901;DMMU 123456 1;40;GP;;12.11.26;;;;\n"
          "EX260902;TSTU-1234562;20;GP;;;10.11.26;18.11.26;\n"
          "IM260903;DMMU1234563;20;GP;;05.11.26;09.11.26;;14.11.26\n")
    write(exports, "LEGACY_CHARGES.csv", "JOB;LN;CODE;DESCRIPTION;CUR;AMOUNT;RATE;INVOICE;POSTED\n"
          "IM260903;1;DEM;DEMO D&D;MYR;255,00;1;DEMO900;14.11.2026\n")
    write(exports, "SE16_PTYMST.txt", "PARTYID\tNAME\tCONTACT\tEMAIL\tNRIC\n"
          "P9001\tTraining Components\tPrivacy Canary\tcanary@example.invalid\t991231-00-0000\n"
          "P9002\tTraining Paperworks\t\t\t\n")
    write(exports, "REF_carrier_free_time_and_tariff.csv",
          "carrier_code,carrier,import_combined_free_days,export_empty_detention_free_days,tier_days,"
          "rate_20ft_RM_per_day,rate_40ft_RM_per_day,valid_from\n"
          "MRDN,Demo carrier,7,5,7,85,150,2026-01-01\n"
          "MRDN,Demo carrier,7,5,thereafter,135,240,2026-01-01\n"
          "PLCN,Demo carrier,5,4,5,90,160,2026-01-01\n"
          "PLCN,Demo carrier,5,4,thereafter,150,260,2026-01-01\n")
    write(company, "telegram_contacts.csv", "chat_id,party_id,company\n90001,P9001,Training Components\n90002,P9002,Training Paperworks\n")
    for index, job, subject, body in [
        (1, "IM260901", "Permit not approved yet", "The import permit is pending agency approval."),
        (2, "EX260902", "VGM missing", "The terminal is holding gate-in without VGM."),
        (3, "IM260903", "Customs examination", "The container was selected for a physical examination."),
        (4, "IM260903", "Released", "Customs release obtained and D/O issued."),
    ]:
        day = "14" if index == 4 else "12"
        write(exports, f"emails/202611{day}_{index:04d}.eml",
              f"Date: {day} Nov 2026 10:00:00 +0800\nSubject: {subject} - {job}\n"
              f"Content-Type: text/plain; charset=utf-8\n\n{body}\n\nBest regards,\nPrivacy Canary\n")
    write(company, "procedures/PROCEDURE_REGISTER.csv",
          "doc_code,version,title,effective_date,status,file\n"
          "SOP-IMP-04,3,Demo permit,01/01/2026,Current,demo_permit.pdf\n"
          "SOP-EXP-01,3,Demo export,01/01/2026,Current,demo_vgm.pdf\n"
          "POL-01,2,Demo liability,01/01/2026,Current,demo_policy.pdf\n")
    procedures = company / "procedures"
    pdf(procedures, "demo_permit.pdf", ["Synthetic practice procedure", "3. Actions: pending permit",
                                        "3.1 Request the application reference and check its status every working day."])
    pdf(procedures, "demo_vgm.pdf", ["Synthetic practice procedure", "4. Actions: missing VGM",
                                    "4.1 Never estimate a VGM. Request the verified measurement."])
    pdf(procedures, "demo_policy.pdf", ["Synthetic practice procedure", "2. Counting days by cause",
                                       "2.1 The total amount multiplied by the days caused determines the share."])
    cases = company / "closed_cases"
    write(cases, "CASE_INDEX.csv", "case_id,direction,file\nCC-2025-999,IMPORT,demo_case.pdf\n")
    pdf(cases, "demo_case.pdf", ["Synthetic practice case", "3. Cause found", "The import permit was pending agency approval.",
                                "5. Outcome", "The permit was approved and the shipment was released."])
    docs = exports / "documents"
    docs.mkdir()
    pdf(docs, "BL_MRDN26999901.pdf", ["BILL OF LADING", "MRDN26999901", "DMMU1234561", "110 CARTONS   9,950.0 KGS"])
    pdf(docs, "PL_SI-26-9991.pdf", ["PACKING LIST", "MRDN26999901", "SI-26-9991",
                                   "TOTAL: 100 cartons Net 9,000.0 kg Gross 9,700.0 kg 10 CBM"])


def serve_tools(port, smtp_port):
    app = Flask("synthetic_channels")
    lock = Lock()
    updates, outgoing, emails = [], [], []

    class Mailbox:
        async def handle_DATA(self, server, session, envelope):
            with lock:
                emails.append(envelope.content.decode(errors="replace"))
            return "250 Message stored"

    @app.route("/", methods=["GET", "POST"])
    def tools():
        if request.method == "POST":
            chat = request.form.get("chat", "")
            message = request.form.get("text", "")
            if chat not in {"90001", "90002", "90999"} or not 1 <= len(message) <= 1000:
                abort(400)
            with lock:
                number = len(updates) + 1
                updates.append({"update_id": number, "message": {"chat": {"id": int(chat), "type": "private"}, "text": message}})
            return redirect("/")
        with lock:
            data = (list(updates), list(outgoing), list(emails))
        columns = []
        for title, items in zip(("Incoming messages", "Captured Telegram replies", "Captured mail"), data):
            rows = "".join(f"<pre>{escape(str(item))}</pre>" for item in items) or "<p>Nothing received yet.</p>"
            columns.append(f"<section><h2>{title}</h2>{rows}</section>")
        return """<!doctype html><html lang="en"><meta charset="utf-8"><title>Demo channels</title>
          <style>body{background:#f4f8f5;color:#142b25;font:16px system-ui;margin:36px auto;max-width:960px;padding:0 20px}
          section,form{background:white;padding:15px 22px;border:1px solid #dbe7e0;border-radius:12px;margin-bottom:12px}
          pre{white-space:pre-wrap;overflow-wrap:anywhere}h2{font-size:18px}input,select,button{font:inherit;padding:8px}
          button{background:#1c6d55;color:white;border:0;border-radius:6px}</style>
          <h1>Synthetic Telegram and mailbox</h1><form method="post"><label>Chat <select name="chat">
          <option value="90001">Demo import customer</option><option value="90002">Demo export customer</option>
          <option value="90999">Unlinked sender</option></select></label>
          <label>Message <input name="text" maxlength="1000" required></label> <button>Send message</button></form>""" + "".join(columns)

    @app.post("/bot<token>/<method>")
    def telegram(token, method):
        if token != "demo":
            abort(404)
        body = request.get_json()
        if method == "getMe":
            return jsonify(ok=True, result={"id": 90000, "username": "freight_demo_bot", "is_bot": True})
        with lock:
            if method == "getUpdates":
                offset = body.get("offset", 0)
                result = [u for u in updates if u["update_id"] >= offset][:50]
            elif method == "sendMessage":
                result = {"message_id": len(outgoing) + 1, "text": body["text"], "chat_id": body["chat_id"]}
                outgoing.append(result)
            else:
                abort(404)
            return jsonify(ok=True, result=result)

    @app.get("/captured")
    def captured():
        with lock:
            return app.response_class(json.dumps({"telegram": outgoing, "emails": emails}), mimetype="application/json")

    smtp = Controller(Mailbox(), hostname="127.0.0.1", port=smtp_port)
    smtp.start()
    try:
        serve(app, host="127.0.0.1", port=port, threads=2)
    finally:
        smtp.stop()
