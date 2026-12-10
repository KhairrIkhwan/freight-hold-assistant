# Privacy Design Note and DPIA

This is a training design for fictional records treated as personal data. It uses the Malaysian PDPA's general, notice and choice, disclosure, security, retention, data integrity and access principles. The 2024 amendment changes controller and processor obligations and introduces duties around breaches and data protection officers where applicable. The business must validate its role, notices, retention schedule, DPO threshold and disclosure arrangements before live use.

## Map and privacy gateway

| Source | What could identify someone | What reaches retrieval and the draft |
| --- | --- | --- |
| Party master, contacts and job exports | Names, contact details, addresses, registration and national ID numbers, chat IDs and linked freight references | Ownership joins happen in the private process. Party master rows and chat IDs never enter retrieval. The customer reply uses the verified shipment reference. |
| Tracker and email | Signatures, sender and recipients, staff or customer names, contact details and free-text incidents | The private parser emits known event categories, dates and source references. It strips signatures before classifying operational mail. Raw messages are absent from the corpus, trace and automatic draft. |
| Text PDFs, scans and images | Names and addresses, ID copies, signatures, handwriting, banking details and driver details | PDFium and Tesseract run locally. ID-card clues cause the page to be dropped. Unrecognized scans do not become evidence. Only known identifiers, field differences and event categories survive the OCR boundary. Images and handwritten pixels never reach the retrieval model. |
| Procedures and older cases | Internal contact details, case participants and incident details | Procedures use reviewed static summaries, accepted only against the registered version and section. Older cases use controlled cause and outcome labels. The vectorizer receives those categories and summaries, never the original words or images. |
| Staff and customer messages | Arbitrary identifiers, private questions and injected instructions | Staff questions map to closed concepts for retrieval. Telegram text is parsed locally and dropped after intake. Tickets store the intent and verified reference, or a generic verification reason. |

The retrieval model receives neither raw files nor personal names, phone numbers, email addresses, ID numbers, handwritten text, signatures, credentials or customer chat IDs. No hosted AI endpoint is configured. The privacy control is positive selection of known fields and summary phrases. It does not depend on recognizing every possible name in OCR. Protected cache entries hold keyed party fingerprints for equality checks and selected shipment fields. Keep the key separate from the published code and do not export the cache.

Re-identification is direct access to the restricted originals rather than reconstructing identities in a model. Authorized staff can follow the source links while reviewing. The server verifies the file is a known linked page and records source access. Case and procedure links go through staff sign-in. A new admin-uploaded version remains unavailable to retrieval until its section mapping is reviewed.

Staff must check a proposed or edited reply for purpose, recipient, source accuracy and unnecessary details. The outbound filter checks the verified shipment, recognizable contact and identity patterns, unrelated references, links and names known from the party master. Free-text edits can introduce information that pattern matching misses. The reviewer is responsible for checking edits before approval.

## Disclosure and transfer assessment

| Recipient | Purpose and minimum disclosure | Safeguards |
| --- | --- | --- |
| Local process | Link evidence, match party ownership, perform OCR and answer staff questions | Private filesystem, authenticated reviewers and generated model corpus. No personal data is transmitted to an AI provider. |
| Official Telegram | Demonstrate reply delivery with the student's own bot | An overseas third-party service. The prototype blocks the official endpoint in course-data mode. Only independently generated demo shipments and private chat updates are permitted. Use a dedicated bot, a verified chat link, a minimal text reply and restricted operator access. |
| Staff SMTP | Alert the assigned staff reviewer and supervisors | The local mailbox or an approved internal relay receives staff role addresses and a ticket URL. The email includes no customer or shipment identifiers. |

For real-world Telegram, the chat ID and chat metadata may be personal data even when the message has no name. The prototype does not authorize a production transfer. Before enabling a production integration, document the permitted basis under section 129, the destination and processing entities, data subject notice, retention and deletion limits, access and disclosure rights, and the residual risk of access to platform data. Record the mitigations and have the organization's privacy lead approve the assessment. Prefer an internal channel if equivalent safeguards cannot be demonstrated.

## DPIA, retention, rights and incident response

| Risk | Impact / likelihood before controls | Control and residual decision |
| --- | --- | --- |
| Wrong customer receives shipment information | High / medium | Out-of-band verification, ownership join, human approval, repeated pre-send check. Review shared accounts and compromised chats before live use. |
| Raw identity data enters an index or third party | High / medium | Local OCR and closed model projection, no image uploads, protected files and synthetic-only live bot. Re-run the canary test after changing the gateway. |
| Staff access or logs reveal more than needed | High / medium | Role and ticket scoping, access audit, generic reminders, least-privilege deployment. Encrypt local disks and monitor privileged access. |
| Unverified expiry or old procedure causes a bad decision | Medium / medium | Current register and section anchors, manual handover, closed cases labeled separately and a reviewer accountable for approval. |

Prototype defaults retain finished ticket records for 90 days and audit events for 180 days. Ticket deletion cascades to its outbox and ticket-linked audit rows. Review unresolved cases before closing them. The local trace rotates at roughly 1 MB and should be deleted under the approved schedule. Govern the retention of source files, private OCR field cache, backups and demo exports separately. Deleting local data does not delete Telegram or mail copies. Treat data access and correction requests as a verified service-desk workflow managed by an authorized privacy lead, with corrections made in the system of record. Securely dispose of obsolete backups and encryption keys according to the retention policy.

For a suspected breach, halt sending, revoke exposed bot or account credentials, preserve restricted evidence and notify the privacy lead. Identify the data and affected parties, classify the harm, and document decisions and containment. The lead follows the applicable Commissioner notification and affected-person requirements, using the official notification service, and coordinates recovery and follow-up testing.

The leak test uses a synthetic name, national-ID pattern and email in private data and in a customer message. The regression suite checks that none appears in automatic drafts, citations, model corpus or masked trace and that outbound validation rejects it. The OCR run separately records excluded ID pages and checks that the persisted schema contains no raw OCR or images. The tests establish behavior for the fixtures and observed input shapes, with residual risk from new formats and human-entered free text.

## Sources

Reviewed 10 December 2026.

- Malaysia Attorney General's Chambers, Personal Data Protection Act 2010, Act 709. [Laws of Malaysia](https://lom.agc.gov.my/act-detail.php?act=709)
- Malaysia Attorney General's Chambers, Personal Data Protection (Amendment) Act 2024, Act A1727. [Laws of Malaysia](https://lom.agc.gov.my/act-detail.php?act=A1727)
- Personal Data Protection Commissioner, current circulars and guidance on breach notification, data protection officers and transfers. [Commissioner portal](https://www.pdp.gov.my/) · [Breach notification service](https://www.pdp.gov.my/pelaporan-pemberitahuan-pelanggaran-data-dbn/)
- Telegram, data processing and international-service terms. [Telegram Privacy Policy](https://telegram.org/privacy)
