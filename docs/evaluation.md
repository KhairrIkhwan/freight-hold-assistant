# Evaluation, cost and time saved

## Evaluation results

The private evaluation used dedicated questions written for the evaluation and a fixed-seed sample of independently labeled, explicitly titled shipment notices. One candidate per represented cause was selected before inspecting the corresponding diagnosis. The corpus is the supplied private dataset. Reproduce the masked measurements with `python -m tests.evaluate_pack` after configuring the private pack. The public tests build unrelated synthetic records. The two checks serve different purposes and the samples are too small to estimate production accuracy.

| Measure | Observed result |
| --- | --- |
| Primary cause on held-out shipment notices | 7/9 top causes agreed. The other two went to manual review. |
| Source trace on those shipment notices | 9/9 source notices appeared in the correct timelines with matching scenario causes. |
| Procedure or abstention, 12 fresh questions | 12/12 for the semantic search and 8/12 for plain keyword overlap. The set included Bahasa Malaysia, indirect phrasing and two unrelated questions. |
| Citation section and page verification | 41/41 semantic results and 42/42 keyword results pointed to a page containing the cited numbered section. |
| D&D dollars and days | Synthetic import example counted 3 days at a total of MYR 255.00, and a 9-day two-tier boundary example totaled MYR 865.00. Both allocations summed to the exact amount and day total. |
| Mismatches | Synthetic example detected both known discrepancies, package count and gross weight. Additional comparison checks apply the procedure’s weight tolerance and compatible units. |
| Documents and OCR | Ingested 474 PDFs, linked 314 document pages to jobs, including 48 OCR pages, and excluded 9 recognizable identity pages. 66 recognized document pages lacked a reliable join. The counts do not measure OCR transcription accuracy. |
| Draft vs manual | Browser test produced drafts for two verified references and routed the unlinked injection example to manual. The customer channel captured one exact reply after the approval click. |
| Privacy and hallucination | The controlled corpus, trace, citations and drafts carried none of the three synthetic canaries. Two unrelated search questions abstained. The browser test verified an unlinked request yielded no shipment details. |
| Concurrent intake and recovery | 48 concurrent calls representing 8 distinct updates wrote 8 tickets. A repeat approval and repeat worker run sent one message. Restart recovery did not replay an uncertain send. |
| Browser and notifications | Staff sign-in, draft, citation links, approval, captured Telegram reply, staff assistant and one reminder were checked with Chromium. The SMTP sink captured one email to both intended role mailboxes. |

The keyword baseline counted overlapping tokens in the same protected document metadata and selected the top procedure. The semantic method searched the same corpus using bilingual concept mapping and a truncated-SVD representation. It found paraphrases such as a request to prove the price, a physical examination asked in Bahasa Malaysia and a port cutoff missed after late paperwork. These questions use a vocabulary that partly overlaps the curated domain. They do not show performance on unfamiliar domains.

## Error analysis

- Two labeled notices did not become the top diagnosis for current evidence. The chronology includes releases and later states, and a single old notice may not establish the present reason. The result was an abstention. The next evaluation should label open and historic causes independently.
- Legacy names frequently ended in the middle of a company suffix. Exact legal-name normalization initially associated 65/100 jobs with a party. A conservative, sufficiently long and unique prefix check recovered the rest in this pack. Identifiers that disagree and nonunique ownership still route to manual review.
- Some scans contain insufficient identifiers or text for a safe match. The implemented scan retry improves orientation, but many recognized pages still cannot be joined confidently. Compare document pages to a private annotated ground truth before relying on scan-only mismatch checks.
- The full corpus does not independently label every mismatch or daily attribution. Conservative allocation and scanned comparisons were tested on explicit synthetic inputs, while posted totals from the class pack remain reconciliation evidence.
- The official course Docker image was absent from the supplied GitHub tree and no BotFather token was available. The same Telegram API adapter and SMTP code were exercised with a loopback test channel. Real Telegram, the official simulator and the student's live presentation remain separate demonstration tasks.

## Cost

The chosen approach is local TF-IDF, truncated SVD and a fixed answer renderer. It sends zero billed prompt tokens, output tokens or embedding tokens to an API. Local token counts in the trace are controlled input concepts and output words. They are not vendor billing units. The measured synthetic draft run logged those counts without recording the actual message.

| Item | Staff question | Incoming customer message | 200 questions and 300 customer messages per day |
| --- | --- | --- | --- |
| Billed input and output tokens | 0 | 0 | 0 |
| API embedding cost | MYR 0 | MYR 0 | MYR 0 |
| Total model/API fees | MYR 0 | MYR 0 | MYR 0 |

Model fee checked 10 December 2026 from the design's zero-API configuration and the retrieval library documentation. A workstation already used by the operations team incurs no incremental hosting invoice. As a budget example, a dedicated MYR 90/month host adds about MYR 3/day, or MYR 0.006 per interaction at 500/day over 30 days. This is an assumption rather than a vendor quote. OCR is a batch cost. Caching by file digest, vector reuse, bounded retries and avoiding repeated OCR reduce it. Review staff time and SMTP or network hosting are outside the model fee estimate. [scikit-learn TruncatedSVD reference](https://scikit-learn.org/stable/modules/generated/sklearn.decomposition.TruncatedSVD.html)

## Time saved

The prototype timing is a local Chromium replay of a held import request with warm services. It includes system wait and browser interactions. Human evidence reading is budgeted at 30 seconds for a short, clearly attributed case. The measured timing does not claim a human reading study. The baseline is a process estimate for a staff member familiar with the source systems.

| Step | Before, minutes | After, minutes |
| --- | ---: | ---: |
| Receive question and locate shipment | 2.00 | 0.01 measured |
| Open draft and collect evidence from tools | 4.50 | 0.01 measured |
| Review evidence, check reasoning and prepare answer | 3.00 | 0.50 staff reading allowance |
| Approve and transmit | 0.50 | 0.01 measured |
| **Total** | **10.00** | **0.53** |

The projected saving is **9.47 minutes, or 94.7%**, for this clearly supported case. The captured stages took 0.56 s, 0.39 s and 0.54 s. Incomplete, contested and scan-only cases take longer because the reviewer must investigate before approving.
