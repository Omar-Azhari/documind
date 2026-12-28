# 4. Hybrid retrieval in PostgreSQL and validated citations

Status: accepted

## Context

Search needs exact matches for identifiers (invoice numbers, SKUs) and some tolerance for wording. Answers to
questions must point at the page they came from, and a wrong citation is worse than no answer.

## Decision

- Chunks are page-bounded passages with character offsets, stored with a generated `tsvector` column and a
  pgvector embedding.
- Lexical search uses `websearch_to_tsquery` and `ts_rank_cd`, with a prefix query for identifiers. Vector
  search uses cosine distance. Hybrid mode fuses the two ranked lists with reciprocal rank fusion (k = 60),
  which works on ranks and needs no score calibration between the two methods.
- The embedding is a 256-dimension vector of hashed word and character n-grams, computed in-process. The UI
  labels it for what it is.
- Question answering is extractive: it returns one line from a retrieved passage, verbatim, with its
  citation, or abstains with a reason when coverage of the question's terms is too low.
- Every citation is checked on the server against the stored chunk it points at. A quote that is not in that
  chunk, or a chunk from another workspace, is marked invalid and never shown as a source.

## Consequences

- One database to operate; search respects the same workspace filter as everything else.
- Hashed vectors help with spelling variants but not with synonyms. Swapping in a different embedding
  means a new adapter in `app/adapters/embeddings.py` and a re-index.
- Extractive answers are sometimes terse (a table row rather than a sentence), but they cannot state anything
  the documents do not.
