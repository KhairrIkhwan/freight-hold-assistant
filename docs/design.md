# Design and architecture

The customer needs a timely explanation. Operations needs a view that makes each claim easy to check. The supervisor handles overdue reviews, exceptions, reassignment and disputes. The administrator controls staff access, customer chat links and procedure revisions. Freight and customs decisions remain with the responsible people.

```mermaid
flowchart LR
    subgraph Local["Private computer and storage"]
      A[Legacy export files] --> I[Parse and join references]
      B[Mail, tracker and shipment PDFs] --> I
      O[Local OCR] --> I
      B --> O
      C[Procedure and case PDFs] --> P[Privacy projection]
      P --> K[Local semantic index]
      I --> F[Timeline, findings and tariff calculations]
      Q[Durable ticket store] --> H[Staff review]
      F --> H
      K --> H
      K --> S[Read-only staff assistant]
      Q --> S
      H --> D[Approved delivery outbox]
      Q --> R[Overdue reminder outbox]
      T[Verify linked private chat] --> Q
    end
    G[Telegram or loopback simulator] --> T
    D --> G
    R --> M[Staff SMTP mailbox]
```

## Shipment evidence

The job report provides canonical job and B/L identifiers. Container formatting is normalized by removing separators and preserving the check digit. When job, B/L and container identifiers provide conflicting joins, the source is held out of the timeline. Ownership uses a unique party mapping against the party master and simulator link file, including uniquely resolvable legacy truncation. No staff-facing record is exposed to a chat while ownership cannot be verified. The app repeats the ownership check before queuing and again before sending.

The tracker importer finds headers instead of assuming one layout. The email parser links the subject and body, ignores generic pre-alerts as hold evidence, assigns zero evidence weight to a coded status and strips signatures before extracting controlled event categories. A dated operational notice has more weight than an undated remark. Similar-strength contradictory diagnoses go to staff review. Closed and released jobs label supported causes as historical. A release provides temporal evidence but may refer to a different phase than a later hold.

Text PDFs use PDFium. Scans use local Tesseract with contrast normalization and right-angle retries for low-confidence pages. Bundle pages are matched individually by explicit references, with invoice-to-shipment links inherited only from an unambiguous related packing list or document. Name comparisons use keyed, normalized equality. The system compares package counts with packages, and goods quantity with goods quantity. Weight differences of one percent or less are treated as cosmetic, using the larger absolute value as the denominator. Names, signatures and IDs are not included in the comparison output. The reviewer can inspect the original linked page.

## D&D

Import combined free time starts on discharge day and the movement stops at empty return. Export empty detention starts at empty pickup and stops at gate-in. The first and last calendar days are counted as movement days in this prototype. An open movement is estimated through 20 November 2026 and is not an automatic charge explanation. The tariff tier is applied per container in date order. Posted invoice totals remain separate and may differ. Posted lines are job-level, so a single-container query does not imply a posted line belongs to that container.

Chargeable days are mapped to documented hold days where credible dates make that possible. An explicit duration or a subsequent release can bound a hold. Undated remarks cannot allocate days. Overlapping causes and unsupported days stay unattributed. Costs are apportioned under POL-01 by the number of days and rounded to cents with the residue carried into the last slice. For rolled export storage, the prototype requires a confirmed loading date and gate-in. It abstains if it cannot establish both dates. The liability display reflects the supplied training rules and identifies a claim party or unknown booking party where appropriate. An approved amount is still not a settled dispute or waiver. Tariff settlement and carrier billing conventions require finance validation.

## AI and human decisions

Local truncated SVD learns relationships in a term-frequency matrix of controlled English summaries. A small domain vocabulary maps Malay and English questions to common concepts. This helps search match by meaning when the wording differs. The procedure and case corpora remain separate in the results. A registered current version must match a reviewed rule and section anchor before the system can cite it. The historical library contributes safe cause and outcome summaries but cannot determine current causation or dictate an action. The service renders the answer from the selected structured evidence instead of asking a language model to reconstruct facts or arithmetic.

The worker prepares a draft or gives staff a reason for manual handling. Staff can edit the approved text. The ticket and outbox transaction records the reviewer, timestamp and text changes before a network send can begin. The staff assistant can only look up allowed tickets and knowledge.
