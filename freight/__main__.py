"""Installation, ingestion and serving entry points."""
import argparse
from getpass import getpass
import json
import os
import sqlite3
from threading import Event, Thread
import time

import requests
from waitress import serve

from .service import Config, Service, secret_file
from .store import Store
from .web import create_app, credentials


def work(service, stop):
    service.store.recover()
    last_retention = 0
    delay, next_poll = 1, 0
    while not stop.is_set():
        clock = time.monotonic()
        if clock >= next_poll:
            try:
                service.poll()
            except (requests.RequestException, ValueError, KeyError, TypeError):
                delay = min(delay * 2, 60)
                service.trace("telegram_poll", "temporary_error")
            else:
                delay = 1
            next_poll = time.monotonic() + delay
        try:
            service.prepare()
            service.delivery()
            service.reminders()
            if clock - last_retention >= 3600 or not last_retention:
                service.store.retention(service.config.ticket_days, service.config.audit_days)
                last_retention = clock
        except (OSError, ValueError, sqlite3.OperationalError):
            service.trace("worker", "temporary_error")
        stop.wait(1)


def main():
    parser = argparse.ArgumentParser(description="Freight Hold Assistant")
    sub = parser.add_subparsers(dest="command", required=True)
    app = sub.add_parser("serve")
    app.add_argument("--host", default="127.0.0.1")
    app.add_argument("--port", type=int, default=3000)
    app.add_argument("--no-ocr", action="store_true")
    audit = sub.add_parser("scan")
    audit.add_argument("--no-ocr", action="store_true")
    init = sub.add_parser("user")
    init.add_argument("username")
    init.add_argument("email")
    init.add_argument("role", choices=("ops", "supervisor", "admin"))
    sub.add_parser("demo-data")
    demo = sub.add_parser("demo-tools")
    demo.add_argument("--port", type=int, default=8092)
    demo.add_argument("--smtp-port", type=int, default=1026)
    args = parser.parse_args()
    config = Config.from_env()
    if args.command == "user":
        password = os.environ.get("FREIGHT_BOOTSTRAP_PASSWORD") or getpass("Initial password: ")
        user = args.username.casefold()
        credentials(user, args.email, args.role, password)
        Store(config.runtime / "tickets.sqlite3").add_user(user, args.email, args.role, password)
        print(f"Created {args.role} account {user}.")
        return
    if args.command == "demo-data":
        from .demo import make_data
        make_data(config.root)
        print("Created synthetic demo records in DATA_DIR.")
        return
    if args.command == "demo-tools":
        from .demo import serve_tools
        serve_tools(args.port, args.smtp_port)
        return
    service = Service(config, ocr=not args.no_ocr)
    if args.command == "scan":
        print(json.dumps({"ingestion": service.shipments.stats, "indexed_sections": len(service.knowledge.entries),
                          "unmapped": service.knowledge.unmapped}, indent=2))
        return
    supplied = os.environ.get("SESSION_SECRET")
    if supplied and len(supplied) < 32:
        parser.error("SESSION_SECRET must have at least 32 characters.")
    key = supplied or secret_file(config.runtime / "session.key")
    flask_app = create_app(service, key)
    stop = Event()
    worker = Thread(target=work, args=(service, stop), daemon=True, name="freight-worker")
    worker.start()
    try:
        print(f"Freight Hold Assistant on {args.host}:{args.port}", flush=True)
        serve(flask_app, host=args.host, port=args.port, threads=6, channel_timeout=30)
    finally:
        stop.set()
        worker.join(timeout=12)


if __name__ == "__main__":
    main()
