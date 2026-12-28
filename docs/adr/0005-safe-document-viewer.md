# 5. Rendering pages as images with a text layer

Status: accepted

## Context

Uploaded PDFs are untrusted. Handing them to the browser's PDF viewer or to PDF.js means running a complex
parser on the client, and PDFs can carry JavaScript, forms and external links. Reviewers still need to see the
page as it looks and select text on it.

## Decision

The worker rasterises each page with PDFium (`pypdfium2`) without initialising forms or JavaScript and stores a
PNG per page. The viewer shows that image with a transparent text layer built from the word boxes pdfplumber
extracted, and draws evidence highlights from the same boxes. Plain-text uploads use a text view. Original
files are only downloadable through short-lived signed URLs, served with `Content-Disposition: attachment`
and `nosniff`.

## Consequences

- No PDF parsing in the browser and no active content from documents.
- Page images cost storage and a rasterisation step per page; page count and parse time are capped.
- Highlights are only drawn where the text layer or OCR produced coordinates, so they are never approximate.
