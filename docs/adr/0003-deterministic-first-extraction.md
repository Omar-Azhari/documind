# 3. Rule-based extraction on word coordinates

Status: accepted

## Context

The product has to run without paid services or API keys, every field needs evidence a reviewer can check,
and the same input should give the same output so that evaluation results mean something. A trained model
would cope better with unfamiliar layouts, but it would need labelled training data, add nondeterminism and
make it harder to show exactly why a value was chosen.

## Decision

The extractor is rule-based and works on word coordinates from pdfplumber
(`app/domain/extraction/deterministic.py`):

1. Lines are split into cells at wide gaps between words.
2. A label pattern must start a cell. The value is the rest of that cell, the next cell on the line, or the cell
   directly below at the same horizontal position (stacked headers).
3. Amount fields take the right-most amount on the line; subtotal and tax are only accepted below the line-item
   header.
4. Line-item columns are found from the header row and rows are assigned cell by cell to the nearest column.
5. Every candidate is kept. If two candidates disagree, the field gets alternatives and a `conflicting_values`
   issue rather than a silent choice.

Every extraction run is kept with the template version and rules version it used, so a reprocessed document
can be compared with its earlier runs.

Confidence is a heuristic score: a base value for how the field was read (inline label, label below, table
row and so on) with caps and penalties for ambiguous dates, ambiguous currency symbols, conflicting candidates
and OCR text. The signals are stored with the score (`app/domain/extraction/base.py`) and the UI labels it as
uncalibrated. Validation problems are separate issues, not part of the score.

## Consequences

- Reproducible output and a fast pipeline with no network calls.
- New layouts need new rules; the evaluation corpus is where regressions show up.
- Coordinates come straight from the PDF text layer, so evidence boxes are exact when they exist and absent
  when they do not (plain text, image-only pages without OCR).
