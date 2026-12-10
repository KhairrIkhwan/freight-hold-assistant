# Freight Hold Assistant

**Capstone 2 · Khairr Ikhwan**

Selat Bestari Logistics staff use this prototype to explain shipment holds and D&D charges at Port Klang. It links the legacy exports, tracker, mail and PDF pages. It combines those facts with current procedures and older cases, and creates a draft for a staff member to review before Telegram delivery. The scenario date is 20 November 2026.

## Demonstration

[![Captioned walkthrough playing in the README](docs/demo-inline.gif)](docs/demo.mp4)

[Play or download the 63-second captioned demonstration](docs/demo.mp4). It uses independently generated training shipments and a loopback Telegram/SMTP simulator.

## Run with the course data

1. Install Python 3.12 or later and Tesseract OCR. Ensure the Tesseract executable is in PATH or set `TESSERACT_CMD`. The web application requires no access to the legacy database.
2. Supply the private course directory containing `exports/` and `company_files/`. Keep it outside any public checkout. Copy `.env.example` to `.env` and set `DATA_DIR` to its absolute path. On Windows, forward slashes also work in the path.
3. Create the virtual environment, install the dependencies and create the three staff accounts. The example mailbox addresses are routed to the simulator.

```sh
python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# Linux or macOS
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m freight user admin admin@example.invalid admin
python -m freight user reviewer operations@example.invalid ops
python -m freight user supervisor supervisor@example.invalid supervisor
python -m freight scan
python -m freight serve
```

Open http://127.0.0.1:3000. The first indexing pass runs local OCR. The protected runtime cache speeds up subsequent loads. `python -m freight scan --no-ocr` provides a text-only diagnostic.

Use the course launch script or Docker Compose with the separately supplied `freight-forwarder-image.tar` to start the official simulator. Set `TELEGRAM_API_BASE=http://127.0.0.1:8082`, a simulator token and `SMTP_PORT=1026`. The app can still run independently when the course image is unavailable. The shipment integration reads the supplied exports and company files.

## Run the self-contained demonstration

Start with a new empty directory for `DATA_DIR` and a separate `RUNTIME_DIR`. Set `TELEGRAM_API_BASE=http://127.0.0.1:8092`, `TELEGRAM_BOT_TOKEN=demo` and `REVIEW_REMINDER_MINUTES=0.1` in the disposable demo environment. Keep the SMTP port at 1026.

```sh
python -m freight demo-data
python -m freight user reviewer operations@example.invalid ops
python -m freight user supervisor supervisor@example.invalid supervisor
python -m freight user admin admin@example.invalid admin
```

Run `python -m freight demo-tools` and `python -m freight serve` in separate terminals. Open http://127.0.0.1:8092 to send messages and see captured Telegram replies and mail.

- As the import customer, ask why training container `DMMU 123456 1` is held. Open the draft, check its citations and approve it. The channel captures one reply after approval.
- As the export customer, ask why `EX260902` has not shipped. Leave that draft pending to see a reminder.
- In Staff assistant, ask what to do when an import permit is pending. Then ask for overdue tickets as a supervisor.
- Repeat a shipment question as the unlinked sender. The queue shows a manual ticket with no shipment details or customer draft.

For the real Telegram demonstration, use a bot you created with BotFather and the independently generated fixture with a dedicated runtime. Set the API base to `https://api.telegram.org`, use the BotFather token in your local `.env` and leave `TELEGRAM_LIVE_SYNTHETIC_ONLY=1`. Send the bot a private message, then have the admin associate that private chat ID with demo customer `P9001` after verification. Ask about `IM260901` and approve the resulting draft. The code restricts the official endpoint to the demo data mode. The report records the live check separately from the local simulator results.

## Roles

| Role | Can do |
| --- | --- |
| Operations executive | Review assigned or unassigned tickets, look up shipment evidence, approve or reject replies |
| Supervisor | Review all tickets, find overdue drafts, reassign work, view approval history and approve replies |
| Administrator | Create accounts, change roles, link verified chats and activate procedure versions |

## Design and results

- [Architecture, data flow and business rules](docs/design.md)
- [Privacy Design Note and DPIA](docs/privacy.md)
- [Security, load management and answer harness](docs/operations.md)
- [Evaluation, cost and time saved](docs/evaluation.md)
- [Versioned answer contract](docs/answer-contract.md) and [masked run log](docs/masked-run.ndjson)

Run the synthetic regression suite with `python -m unittest discover -s tests -v`.

## Assumptions and improvement plan

The prototype treats explicit job-specific operational notices as stronger evidence than a status code or an undated remark. An export VGM or K2 problem gets a different procedure from an import customs query. A case from the historical library can supply context for staff, while the current shipment diagnosis comes from shipment records. Confirm scan-only discrepancies against the original pages. Check estimates against carrier invoices, especially if an empty return or release date is missing.

First, operations should record a structured cause, start and end timestamps, responsible party and source link at each hold. This is about two staff workshops and one week to prototype with operations and finance. Start with the most common causes and use evidence links without names or ID scans. Better capture has more effect on attribution than a more elaborate chat model.

Next, spend one or two development weeks on higher-resolution scan recovery, container-level release events and a durable carrier acknowledgement process. Have finance independently verify the attribution on a sample of at least 30 invoices. For a larger rollout, IT should use managed storage and a multi-worker queue, while the privacy lead and operations owners review the roles, retention and overseas messaging. The prototype uses SQLite for its own state. It never connects to the legacy database.

AI assistance was used to implement and test the prototype and draft documentation. The runtime uses local, vocabulary-constrained retrieval and a deterministic answer renderer. Staff verify the evidence and decide what to send.

[MIT License](LICENSE)
