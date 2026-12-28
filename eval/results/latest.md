# DocuMind evaluation report

Run `7062cd18-ce02-4df3-b504-3fefc4fc59f7` finished 2026-12-28T12:11:56.684828+00:00 in 24577 ms.
Dataset `documind-synthetic@v1` (checksum `7bc5b2866425`), extraction `deterministic/rules-2026.12`, OCR `auto`, embeddings `hashed-ngrams-v1-256`, git `ddbcb1a`.

These numbers are measured on a small synthetic corpus that was also used while building the rules. Treat them as a regression suite, not as evidence of accuracy on real documents.

| Metric | Value |
|---|---|
| Documents / extraction documents | 22 / 19 |
| Classification accuracy | 0.909 |
| Field micro precision / recall | 1.0 / 0.89 |
| Field accuracy (incl. correct absences) | 0.9 |
| Line-item row precision / recall | 1.0 / 0.973 |
| Retrieval lexical recall@1/3/5, MRR | 0.8 / 0.933 / 0.933, 0.856 |
| Retrieval vector recall@1/3/5, MRR | 0.8 / 1.0 / 1.0, 0.878 |
| Retrieval hybrid recall@1/3/5, MRR | 0.933 / 1.0 / 1.0, 0.956 |
| QA answer accuracy (5 answerable) | 1.0 |
| QA abstention accuracy (3 unanswerable) | 1.0 |
| Citation validity (5 citations) | 1.0 |

## Per-field

| Field | Applicable | Precision | Recall | Accuracy |
|---|---|---|---|---|
| supplier_name | 14 | 1.0 | 0.857 | 0.857 |
| invoice_number | 14 | 1.0 | 0.846 | 0.857 |
| invoice_date | 14 | 1.0 | 0.857 | 0.857 |
| due_date | 14 | 1.0 | 0.833 | 0.857 |
| po_reference | 14 | 1.0 | 1.0 | 1.0 |
| currency | 19 | 1.0 | 0.895 | 0.895 |
| subtotal | 19 | 1.0 | 0.895 | 0.895 |
| tax | 14 | 1.0 | 0.857 | 0.857 |
| total | 19 | 1.0 | 0.895 | 0.895 |
| payment_terms | 14 | 1.0 | 0.833 | 0.857 |
| po_number | 5 | 1.0 | 1.0 | 1.0 |
| buyer_name | 5 | 1.0 | 1.0 | 1.0 |
| vendor_name | 5 | 1.0 | 1.0 | 1.0 |
| order_date | 5 | 1.0 | 1.0 | 1.0 |
| delivery_date | 5 | 1.0 | 1.0 | 1.0 |

## Flags

| Flag | TP | FP | FN | Precision | Recall |
|---|---|---|---|---|---|
| total_mismatch | 2 | 0 | 0 | 1.0 | 1.0 |
| conflicting_values | 1 | 0 | 0 | 1.0 | 1.0 |
| missing_required | 1 | 0 | 0 | 1.0 | 1.0 |
| untrusted_instructions | 2 | 0 | 0 | 1.0 | 1.0 |
| ambiguous_date | 2 | 0 | 0 | 1.0 | 1.0 |
| ocr_unavailable | 2 | 0 | 0 | 1.0 | 1.0 |
