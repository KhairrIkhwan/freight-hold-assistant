"""Staff interface and server-side authorization."""
from functools import wraps
from hashlib import sha256
from io import BytesIO
import json
import re
import secrets
import sqlite3

from flask import (Flask, abort, flash, g, jsonify, redirect, render_template, request,
                   send_file, session, url_for)
import pypdfium2 as pdfium
from werkzeug.security import check_password_hash

from .domain import AS_OF, INJECTION, parse_date
from .knowledge import CARDS, Knowledge, PROMPT_VERSION, query_features
from .pdfs import pdf_text, safe_file
from .store import REVIEWERS, now, record, time_label


ROLES = {"ops": "Operations executive", "supervisor": "Supervisor", "admin": "Administrator"}
USERNAME = re.compile(r"[a-z][a-z0-9_.-]{2,31}")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,100}\.[A-Za-z]{2,25}")


def credentials(username, email, role, password):
    if not USERNAME.fullmatch(username) or not EMAIL.fullmatch(email) or role not in ROLES or not 12 <= len(password) <= 128:
        raise ValueError("Enter a valid username, staff email, role, and password of 12 to 128 characters.")


def create_app(service, key):
    app = Flask(__name__)
    app.config.update(SECRET_KEY=key, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=service.config.secure_cookie, PERMANENT_SESSION_LIFETIME=28800,
                      MAX_CONTENT_LENGTH=8_000_000, MAX_FORM_MEMORY_SIZE=65536)
    store = service.store

    @app.before_request
    def user_context():
        account = session.get("staff")
        g.user = store.user(account) if account else None
        if request.method == "POST":
            token = request.form.get("csrf", "")
            value = session.get("csrf", "")
            if not value or not secrets.compare_digest(value, token):
                abort(400, "This form expired. Reload the page and try again.")

    @app.after_request
    def security(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self'; style-src 'self'; "
                                                       "img-src 'self' data:; object-src 'none'; "
                                                       "frame-ancestors 'none'; form-action 'self'; base-uri 'none'")
        return response

    @app.context_processor
    def layout():
        return {"roles": ROLES, "csrf": session.setdefault("csrf", secrets.token_urlsafe(24)),
                "time_label": time_label, "scenario": AS_OF, "version": PROMPT_VERSION}

    def roles_allowed(*values):
        def decorate(handler):
            @wraps(handler)
            def guarded(*args, **kwargs):
                if not g.user:
                    return redirect(url_for("login"))
                if g.user["role"] not in values:
                    abort(403)
                return handler(*args, **kwargs)
            return guarded
        return decorate

    def reviewer(handler):
        return roles_allowed(*REVIEWERS)(handler)

    def allowed_ticket(ticket_id):
        rows = store.visible(g.user, ticket_id)
        if not rows:
            abort(404)
        return rows[0]

    def staff_trace(action, ticket=None):
        with store.connect(write=True) as db:
            record(db, g.user["id"], ticket, action)

    @app.get("/health")
    def health():
        return jsonify(status="ok")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if g.user:
            return redirect(url_for("home"))
        if request.method == "POST":
            ip = sha256((request.remote_addr or "local").encode()).hexdigest()
            if not store.rate("login:" + ip, 14, 300):
                abort(429)
            user = store.user(request.form.get("username", "").strip().casefold(), "username")
            password = request.form.get("password", "")
            if user and len(password) <= 128 and check_password_hash(user["password"], password):
                session.clear()
                session["staff"] = user["id"]
                session.permanent = True
                return redirect(url_for("home"))
            flash("The username or password was incorrect.", "error")
        return render_template("login.html", title="Staff sign-in")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.get("/")
    @roles_allowed(*ROLES)
    def home():
        if g.user["role"] == "admin":
            return redirect(url_for("admin"))
        tickets = store.visible(g.user)
        counts = store.review_counts(g.user, service.config.review_seconds)
        return render_template("inbox.html", title="Review queue", tickets=tickets, **dict(counts))

    @app.get("/counts")
    @reviewer
    def counts():
        return jsonify(pending=store.review_counts(g.user, service.config.review_seconds)["pending"])

    @app.get("/tickets/<int:ticket_id>")
    @reviewer
    def ticket(ticket_id):
        item = allowed_ticket(ticket_id)
        job = service.shipments.jobs.get(item["job"])
        findings = service.shipments.findings(job, set(json.loads(item["boxes"]))) if job else None
        current = {(c.kind, c.code, c.version, c.page, c.section) for c in service.knowledge.entries}
        cites = [c for c in json.loads(item["citations"]) if (c["kind"], c["code"], c["version"], c["page"], c["section"]) in current]
        if job:
            staff_trace("opened_ticket_evidence", ticket_id)
        return render_template("ticket.html", title=f"Ticket #{ticket_id}", ticket=item, findings=findings, citations=cites,
                               history=store.history(ticket_id), staff=store.users())

    @app.post("/tickets/<int:ticket_id>")
    @reviewer
    def ticket_action(ticket_id):
        item = allowed_ticket(ticket_id)
        action = request.form.get("action")
        try:
            body = request.form.get("reply", "")
            if action == "approve":
                if not service.telegram.enabled:
                    raise ValueError("Configure a Telegram connection before approving a send.")
                job = service.shipments.jobs.get(item["job"])
                if not job or job["owner"] != item["owner"]:
                    raise ValueError("The owning customer must be verified before sending.")
                body = service.clean_outbound(body, job)
            staff_id = request.form.get("reviewer")
            store.action(g.user, ticket_id, int(request.form.get("version", 0)), action, body,
                         int(staff_id) if staff_id else None)
            flash("Ticket updated.", "success")
        except ValueError as err:
            flash(str(err), "error")
        except PermissionError:
            abort(403)
        return redirect(url_for("ticket", ticket_id=ticket_id))

    @app.route("/shipments", methods=["GET", "POST"])
    @reviewer
    def shipment():
        findings = None
        if request.method == "POST":
            if not store.rate(f"shipment:{g.user['id']}", 40):
                abort(429)
            query = request.form.get("query", "")[:1000]
            staff_trace("shipment_lookup")
            job, containers = service.shipments.find(query)
            if job and not INJECTION.search(query):
                findings = service.shipments.findings(job, containers)
            else:
                flash("No unique shipment could be verified from that reference.", "error")
        return render_template("shipment.html", title="Shipment evidence", findings=findings)

    @app.route("/assistant", methods=["GET", "POST"])
    @roles_allowed(*ROLES)
    def assistant():
        citations, answer, rows = [], "", []
        if request.method == "POST":
            if not store.rate(f"assistant:{g.user['id']}", 30):
                abort(429)
            question = request.form.get("question", "")[:1000]
            refs = re.findall(r"(?:ticket\s*#?\s*|#)(\d{1,8})\b", question, re.I)
            if not question or INJECTION.search(question):
                answer = "No matching procedure or case. The assistant only reads permitted records."
            elif refs or re.search(r"\btickets?\b", question, re.I) or (
                re.search(r"\boverdue\b", question, re.I) and not query_features(question)
            ):
                if g.user["role"] in REVIEWERS:
                    visible = store.visible(g.user, int(refs[0])) if refs else store.visible(g.user)
                    is_overdue = "overdue" in question.casefold()
                    rows = [t for t in visible if not is_overdue or t["status"] == "Pending review" and
                            t["drafted"] < now() - service.config.review_seconds][:10]
                answer = "Ticket status within your role" if rows else "No matching ticket is available within your role."
            else:
                citations = service.knowledge.search(question)
                if g.user["role"] == "admin":
                    citations = [entry for entry in citations if entry["kind"] == "procedure"]
                kinds = {c["kind"] for c in citations}
                if not citations:
                    answer = "No matching procedure or case."
                elif kinds == {"case"}:
                    answer = "No matching current procedure. A similar historical case was found."
                elif kinds == {"procedure"}:
                    answer = "Current procedure guidance. No matching closed case."
                else:
                    answer = "Current guidance and historical cases"
            staff_trace("staff_assistant")
            service.trace("staff_assistant", "matched" if citations or rows else "miss", len(citations),
                          len(query_features(question)), sum(len(c["text"].split()) for c in citations))
        return render_template("assistant.html", title="Staff assistant", citations=citations, answer=answer, tickets=rows)

    @app.get("/knowledge/<kind>/<code>")
    @roles_allowed(*ROLES)
    def knowledge(kind, code):
        if g.user["role"] == "admin" and kind != "procedure":
            abort(403)
        path = service.knowledge.sources.get((kind, code))
        if not path:
            abort(404)
        try:
            path = safe_file(path.parent, path.name)
        except ValueError:
            abort(404)
        staff_trace("opened_knowledge_source")
        return send_file(path, mimetype="application/pdf", download_name=code + ".pdf", conditional=False)

    @app.get("/shipments/<job_id>/documents/<file>/<int:page>")
    @reviewer
    def shipment_document(job_id, file, page):
        job = service.shipments.jobs.get(job_id)
        if not job or not any(d["file"] == file and d["page"] == page for d in job["documents"]):
            abort(404)
        try:
            path = safe_file(service.shipments.exports / "documents", file)
            output = BytesIO()
            with pdfium.PdfDocument(path) as original, pdfium.PdfDocument.new() as selected:
                selected.import_pages(original, [page - 1])
                selected.save(output)
        except (ValueError, OSError, pdfium.PdfiumError):
            abort(404)
        output.seek(0)
        staff_trace("opened_shipment_source")
        return send_file(output, mimetype="application/pdf", download_name=f"shipment-page-{page}.pdf", conditional=False)

    @app.get("/shipments/<job_id>/emails/<file>")
    @reviewer
    def shipment_email(job_id, file):
        job = service.shipments.jobs.get(job_id)
        if not job or not any(e.get("file") == file for e in job["events"]):
            abort(404)
        try:
            text = service.source_email(file)
        except OSError:
            abort(404)
        staff_trace("opened_shipment_source")
        return render_template("source.html", title="Restricted email evidence", source=text)

    @app.route("/admin", methods=["GET", "POST"])
    @roles_allowed("admin")
    def admin():
        if request.method == "POST":
            action = request.form.get("action")
            try:
                if action == "user":
                    user = request.form.get("username", "").strip().casefold()
                    email = request.form.get("email", "").strip()
                    role = request.form.get("role", "")
                    password = request.form.get("password", "")
                    credentials(user, email, role, password)
                    store.add_user(user, email, role, password, g.user["id"])
                elif action == "access":
                    role = request.form.get("role")
                    if role not in ROLES:
                        raise ValueError("Choose a supported role.")
                    store.set_role(int(request.form.get("user_id", 0)), role, request.form.get("active") == "yes", g.user["id"])
                elif action == "link":
                    chat = request.form.get("chat", "").strip()
                    party = request.form.get("party", "").strip().upper()
                    if not re.fullmatch(r"[1-9]\d{0,19}", chat) or (party and party not in service.shipments.parties):
                        raise ValueError("Choose a valid private chat and customer code.")
                    store.link(chat, party, g.user["id"])
                elif action == "procedure":
                    upload = request.files.get("procedure")
                    code = request.form.get("code", "").strip().upper()
                    version = int(request.form.get("version", 0))
                    baseline = max((card[1] for card in CARDS if card[0] == code), default=0)
                    if not upload or not baseline or not baseline < version <= 99:
                        raise ValueError("Choose a known procedure code and a newer version.")
                    with service.reload_lock:
                        folder = service.config.runtime / "procedures"
                        folder.mkdir(exist_ok=True, mode=0o700)
                        filename = f"{code}_v{version}.pdf"
                        path = folder / filename
                        if path.exists():
                            raise ValueError("This version is already stored.")
                        try:
                            upload.save(path)
                            path.chmod(0o600)
                            page = next(pdf_text(safe_file(folder, filename, 8_000_000)), "")
                            effective = re.search(r"effective\s+(\d{2}/\d{2}/\d{4})", page, re.I)
                            day = parse_date(effective[1]) if effective else None
                            if not (re.search(rf"{re.escape(code)}\b.*?\bversion\s+{version}\b", page, re.I | re.S)
                                    and re.search(r"status:\s*current", page, re.I) and day and day <= AS_OF):
                                raise ValueError("The first page must declare the matching code, version, current status and effective date.")
                            overrides = store.overrides()
                            overrides[code] = {"version": version, "root": str(folder), "file": filename}
                            updated = Knowledge(service.shipments.company, overrides)
                            store.activate(code, version, filename, folder, g.user["id"])
                            service.knowledge = updated
                        except (OSError, ValueError, pdfium.PdfiumError):
                            path.unlink(missing_ok=True)
                            raise
                        if code in updated.unmapped:
                            flash("Current version saved. The assistant will abstain until its new sections have been reviewed.", "notice")
                else:
                    abort(400)
                flash("Settings saved.", "success")
            except sqlite3.IntegrityError:
                flash("That username is already in use.", "error")
            except (ValueError, OSError, pdfium.PdfiumError) as err:
                flash(str(err) if isinstance(err, ValueError) else "The document could not be validated.", "error")
            return redirect(url_for("admin"))
        return render_template("admin.html", title="Administration", staff=store.users(),
                               parties=sorted(service.shipments.parties), unmapped=service.knowledge.unmapped,
                               documents=sorted({e.code for e in service.knowledge.entries if e.kind == "procedure"}
                                                | set(service.knowledge.unmapped)))

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(413)
    @app.errorhandler(429)
    def request_error(error):
        return render_template("error.html", title=error.name, message=error.description), error.code

    return app
