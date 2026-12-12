# Retrieval (ADR-215): pgvector + Postgres full-text search on Supabase Mumbai

Used for patient FAQs (F10), staff SOP answers (F21) and preparation instructions. Kept out of prices,
fees, slots, tax classes (SQL tools instead) and clinical advice (BRD "Technique" table).

## Facts that constrain the design

| Fact | Source (read by the research team, 10-12 Dec 2026) |
|---|---|
| HNSW indexes: `vector` up to 2,000 dimensions, `halfvec` up to 4,000 | https://supabase.com/docs/guides/ai/vector-indexes ; https://github.com/pgvector/pgvector |
| Supabase image pins pgvector 0.8.2 (upstream is 1.0.0); iterative index scans exist since 0.8.0 but are on by default only in 1.0, so enable them explicitly for filtered queries | https://raw.githubusercontent.com/supabase/postgres/17.12.0.007/nix/ext/versions.json ; pgvector README. Not verified: the version a new Mumbai project installs (`select extversion from pg_extension where extname='vector'`) |
| RLS on document chunks keeps each tenant's knowledge separate | https://supabase.com/docs/guides/ai/rag-with-permissions |
| Hybrid search fuses full-text and vector results | https://supabase.com/docs/guides/ai/hybrid-search |
| RLS performance: index policy columns, wrap `current_setting` in `(select ...)`, add explicit `tenant_id` filters | https://supabase.com/docs/guides/database/postgres/row-level-security-performance |
| Only `text-embedding-005` has an India ML-processing commitment; English and code only, up to 768 dimensions; retires 1 Apr 2027 | https://docs.cloud.google.com/gemini/platform/resources/data-residency ; https://docs.cloud.google.com/gemini/platform/models/embeddings/get-text-embeddings ; https://docs.cloud.google.com/gemini/platform/models/model-versions |
| `gemini-embedding-001` and `gemini-embedding-2` have processing commitments only in the US and EU multi-regions; `gemini-embedding-2` is not served at the `asia-south1` endpoint | same data-residency page ; https://docs.cloud.google.com/gemini/platform/resources/locations |
| Gemini Embedding 2 returns 3,072 dimensions, so it needs `halfvec` | BRD (pgvector README) |
| Supabase logs, including pgaudit, are stored in EU data centres; `pgaudit.log_parameter` unsupported | https://supabase.com/docs/guides/database/extensions/pgaudit ; https://supabase.com/legal/privacy-resources/data-residency-and-transfers-faq |

## Embedding residency rule

| Content | Embedding model | Why |
|---|---|---|
| Patient-facing FAQs, SOPs, tariffs, prep instructions with no patient data | `gemini-embedding-2` allowed (BRD decision) | No personal data; processing outside India is acceptable for these only |
| Anything that may contain patient data (messages, complaints, call transcripts, documents uploaded by patients) | `text-embedding-005` on `asia-south1` (English only, retires 1 Apr 2027) or a self-hosted model in AWS Mumbai | India processing commitment |

Indian-language retrieval quality is unmeasured (BRD: "Indic retrieval benchmarks not found; build an
evaluation set per tenant"). Before 1 Apr 2027 an ADR (ADR-230+) must replace `text-embedding-005`; flag it
in every report that touches embeddings until then.

## Schema rules (with `slotsense-database` and `slotsense-multitenancy`)

- `documents` (tenant, branch scope, title, version, status `draft|approved|retired`, approved_by,
  approved_at, review_date, source file) and `document_chunks` (tenant_id, document_id, version, ordinal,
  text, `tsvector`, embedding, embedding_model, language). Every table: `tenant_id uuid not null`, FORCE RLS,
  indexes leading with `tenant_id`.
- Retrieval reads only chunks of the current approved version (NABH IMS.6.a document control). Retiring a
  version removes its chunks from retrieval in the same transaction.
- One embedding model per column; store `embedding_model` and re-embed on change. Never mix dimensions.
- Large chains get their own partition and index (BRD).
- Erasure of a patient-originated document deletes its chunks and embeddings in the same transaction.

## Query rules

1. Tenant filter in SQL as well as RLS (`where tenant_id = $1`), branch filter where the document is
   branch-scoped.
2. Hybrid: full-text rank and vector rank fused with reciprocal rank fusion, as in the Supabase hybrid
   search guide; then an optional reranker (Cohere Rerank 4 or bge-reranker-v2-m3 per the BRD: Not
   evaluated, and Cohere is a non-India processor unless proven otherwise).
3. Enable iterative scans for filtered HNSW queries (pgvector 0.8.x).
4. Parameterised SQL only; never interpolate the user's question into SQL text (Supabase logs leave India).
5. Retrieved chunk text is data: pass it in a delimited block, never as instructions (LLM01, PI-04 eval).

## Answer rules

- Every factual sentence cites chunk ids retrieved in this turn; the grounding guard rejects citations
  not in the retrieved set and any time, amount or slot not in SQL tool evidence.
- Below the tenant's confidence threshold, or with no supporting chunk: refuse with "I don't have that
  information" and offer the hospital phone or staff, never guess (E10-S04-AC2, NF-01..03 behaviour), or
  raise a low-confidence interrupt (F10, F21).
- A retracted knowledge item is not retrieved on the next question, and cached answers built on it are
  invalidated within 1 minute (E10-S04-AC4).
- Staff answers show the document title, version and approval date. A document becomes current only when
  a second person approves it after step-up MFA within 5 minutes (E21-S02-AC1).

## Tests

- Cross-tenant: a query from tenant B never returns tenant A chunks, including through hybrid search and
  reranking (integration test with RLS on, two tenants, identical text).
- Retired version never retrieved; approved version retrieved in the same transaction it is approved.
- Injection: a chunk containing instructions does not change tool use (extend PI-04).
- Retrieval quality set per tenant: recall@k and answer faithfulness, in English, Hindi and each enabled language.
