# Project 1 Planning: The Unofficial Guide

> Write this document before you write any pipeline code.
> Your spec and architecture diagram are what you'll use to direct AI tools (Claude, Copilot, etc.) to generate your implementation — the more specific they are, the more useful the generated code will be.
> Update the Retrieval Approach and Chunking Strategy sections if you change your approach during implementation.
> Update this file before starting any stretch features.

---

## Domain

<!-- What domain did you choose? Why is this knowledge valuable and hard to find through official channels? -->
My domain is an unofficial guide for CS courses at SFSU. While the official course catalog tells you what a course covers, the information students actually need — how difficult the exams are, which professors are worth taking, how much time a course demands per week, which sections to avoid — is scattered across Discord servers, Reddit threads, Rate My Professor reviews, and past syllabi that most incoming students don't know to look for. This RAG system mimics the experience of asking an upperclassman: it surfaces institutional memory that lives only in student communities and isn't indexed anywhere a freshman would naturally search.

---

## Documents

<!-- List your specific sources: URLs, subreddit names, forum threads, or file descriptions.
     Aim for at least 10 sources that together cover different subtopics or perspectives within your domain. -->

| # | Source | Description | URL or location |
|---|--------|-------------|-----------------|
| 1 | Syllabus (×15) | CSC 648 — Souza; grading, milestones, team structure | `documents/syllabi/csc648_syllabus_anthonysouza.txt` |
| 2 | Syllabus | CSC 415 — Bierman; grading breakdown, project list | `documents/syllabi/csc415_syllabus_robertbierman.txt` |
| 3 | Syllabus | CSC 510 — Ortiz; software process, grading | `documents/syllabi/csc510_syllabus_joseortiz.pdf` |
| — | | *...12 more syllabi in `documents/syllabi/`* | |
| 4 | Discord (×40 files, 28 channels) | CSC 648 — professor comparisons, team tips, workload, 2021–2023 | `documents/discord/csc648_discord.md` |
| 5 | Discord | CSC 600 — multi-year thread archive (2021–2025) | `documents/discord/csc600_discord_2024.md` |
| 6 | Discord | class-reviews — cross-course general reviews and warnings | `documents/discord/class-reviews_discord_2024.md` |
| — | | *...37 more Discord files in `documents/discord/`* | |
| 7 | RMP (×28) | Professor Anthony Souza — up to 30 most recent reviews | `documents/rmp/anthony_souza.md` |
| 8 | RMP | Professor Robert Bierman — up to 30 most recent reviews | `documents/rmp/robert_bierman.md` |
| — | | *...26 more professor review files in `documents/rmp/`* | |
| 9 | Catalog (×47) | CSC 648 course listing — description, units, prereqs | `documents/catalog/csc648.md` |
| 10 | Catalog | CSC 415 course listing — description, units, prereqs | `documents/catalog/csc415.md` |
| — | | *...45 more course catalog pages in `documents/catalog/`* | |

---

## Chunking Strategy

<!-- How will you split documents into chunks?
     State your chunk size (in tokens or characters), overlap size, and explain why those
     numbers fit the structure of your documents.
     A review-heavy corpus warrants different chunking than a long FAQ. -->

**Chunk size:** ~400 tokens (~1,600 characters) for catalog and syllabi; individual review blocks for RMP

**Overlap:** ~50 tokens for syllabi; 0 for Discord thread blocks, RMP reviews, and catalog sections

**Splitting logic by source type:**

- **Discord** — pre-segmented into thread blocks delimited by `---`. Each block is one reply chain — a semantically atomic unit (question + responses). Split at `---` boundaries; no overlap needed since threads don't share context across boundaries.
- **RMP** — each individual review is its own chunk. Reviews are already separated by `---` in the normalized format. Grouping multiple reviews into one chunk causes embedding averaging that blurs sentiment signals (e.g., "great professor" and "avoid at all costs" in the same chunk produces a muddled embedding). No overlap.
- **Catalog** — split on `##` headings. Catalog sections (description, prerequisites, units) are authoritative and self-contained under each heading. 400-token cap as a fallback for any unusually long section. No overlap needed since headings clearly delimit topics.
- **Syllabi** — recursive splitting: try `##` headings first, fall back to `\n\n` paragraph breaks, then `\n`, then character-level as a last resort. 350–400 token target per chunk with ~50-token overlap at fallback split points. Recursive splitting handles the variability across professors — some use heading-structured sections, others use dense paragraph blocks or tables, and the fallback chain prevents any format from producing oversized or orphaned chunks.

400 tokens is large enough to hold a complete grading breakdown or catalog section while staying within a range where `all-MiniLM-L6-v2`'s 256-token sequence limit captures the most signal-dense content near the start of each chunk. RMP review chunks will naturally fall below 256 tokens, giving the embedding model the full review with no truncation.

---

## Retrieval Approach

<!-- Which embedding model are you using (e.g., all-MiniLM-L6-v2 via sentence-transformers)?
     How many chunks will you retrieve per query (top-k)?
     If you were deploying this for real users and cost wasn't a constraint, what tradeoffs
     would you weigh in choosing a different embedding model — context length, multilingual
     support, accuracy on domain-specific text, latency? -->

**Embedding model:** `all-MiniLM-L6-v2` via `sentence-transformers` (local, no API cost)

**Top-k:** 5

**Production tradeoff reflection:** `all-MiniLM-L6-v2` is a strong default — fast, free, and good at semantic similarity on short conversational text. Its main limitation is the 256-token sequence cap: any chunk longer than that gets silently truncated before embedding, which is why chunking is kept tight. In a production deployment with no cost constraint, the main tradeoffs to weigh would be:

- **Context length**: `all-mpnet-base-v2` or `text-embedding-3-large` (OpenAI) support much longer sequences — important if syllabi sections run long and truncation loses grading details.
- **Domain specificity**: A model fine-tuned on student Q&A or educational text (e.g., from a university forum corpus) would likely outperform a general-purpose model on retrieval precision for course-specific jargon ("curve," "10% attendance," "5 sprints"). No such model is readily available off-the-shelf.
- **Multilingual support**: Not needed here — all documents are English.
- **Latency**: `all-MiniLM-L6-v2` runs in ~5ms per chunk on CPU. `text-embedding-3-large` via API adds network round-trips and ~$0.13/million tokens. For a low-traffic internal tool the cost is negligible, but local inference stays preferable for a student project with no API budget.

**Metadata filtering:** `COURSE`, `SOURCE`, and `DATE` fields are stored in ChromaDB and used as follows:
- For course-specific queries, a `where` clause (e.g., `{"COURSE": "CSC 648"}`) is applied by default. Given that professor names and course nicknames are OOV tokens for `all-MiniLM-L6-v2`, relying on semantic similarity alone risks cross-course contamination — filtering by course number is the primary disambiguation mechanism, not a fallback.
- For cross-course queries ("which upper-division courses have the heaviest workload?"), the filter is omitted intentionally.

**Metadata prefix embedding:** RMP and Discord chunks are embedded with a prepended context string — `"Professor: [name] | Course: CSC XXX | [review text]"` — so the vector itself is shaped by the course and professor name. The stored chunk text remains the raw review; only the embedded representation includes the prefix. This complements the `where` clause: the prefix improves vector precision, the filter narrows the search space.

**Top-k tuning:** The default of k=5 will be adjusted by query type during evaluation:
- Opinion aggregation or multi-year queries (e.g., "how has opinion of CSC 600 changed over time?") → k=7, to surface chunks across multiple years and sources.
- Factual/grading queries (e.g., "what is the grading breakdown for CSC 648?") → k=2–3, to avoid diluting a precise answer with weakly-related chunks.

---

## Evaluation Plan

<!-- List your 5 test questions with their expected correct answers.
     Questions should be specific enough that you can judge whether the system's response
     is right or wrong. "What are good dining halls?" is too vague.
     "What do students say about wait times at [dining hall name] during lunch?" is testable. -->

| # | Question | Expected answer |
|---|----------|-----------------|
| 1 | What do students say about the workload in CSC 648? | Heavy workload; project-heavy with 5 sprints; team coordination is the main challenge |
| 2 | Is CSC 415 hard and what should I know going in? | Regarded as one of the harder upper-division courses; requires solid C skills; OS concepts (processes, memory management, file systems) are tested heavily |
| 3 | What professor teaches CSC 675 and is the course recommended? | Joseph Hui; generally regarded as a solid database course; workload is moderate and lectures are well-organized |
| 4 | What are the grading components for CSC 648 according to the syllabus? | Based on syllabus: team project milestones, sprint demos, individual contributions tracked via GitHub; no traditional exams |
| 5 | How has student opinion of CSC 600 changed over the years? | Consistent reputation as one of the harder grad courses; workload and difficulty complaints appear across 2021–2024 threads |

---

## Anticipated Challenges

<!-- What could go wrong? Name at least two specific risks with reasoning.
     Consider: noisy or inconsistent documents, missing source attribution, off-topic
     retrieval, chunks that split key information across boundaries. -->

1. **Chunk boundary splitting in Discord threads**: Discord messages are short and conversational — a question and its accepted answer often span 3–5 separate messages posted minutes apart. A fixed-character chunker will frequently cut mid-conversation, leaving a chunk that contains a question with no answer, or an answer with no question. Retrieval then returns incomplete context and the LLM can't give a useful response. Mitigation: split on `---` block separators (which already mark thread boundaries in the exported .md files) rather than on raw character count.

2. **Professor name and course nickname OOV collisions**: Students refer to courses by number only ("648"), by nickname ("softeng"), or by professor last name ("Souza's class"). The `all-MiniLM-L6-v2` model has no course-specific vocabulary — "Souza" and "Bierman" are treated as opaque tokens with no semantic neighborhood. A query like "is Souza's 648 worth it?" may retrieve chunks about a different Souza course or miss the right ones entirely. Mitigation: apply a `where={"COURSE": "<detected course number>"}` filter by default for any course-specific query, and prepend professor name and course number to RMP/Discord chunk embeddings so the vector itself carries that signal.

3. **pdfplumber failing to parse syllabus PDFs**: pdfplumber extracts the text layer of a PDF — it cannot read scanned images or PDFs where text is embedded as vector graphics. Some professor syllabi may be scanned documents or exported from tools that produce non-standard text encoding. The result is an empty or garbled string that gets ingested as a near-empty chunk, which retrieves for almost any query and poisons context. Mitigation: after ingestion, check each parsed document's character count against a minimum threshold (e.g., under 200 characters for a document expected to be 1–5 pages is a red flag); log and skip files that fail the check rather than ingesting garbage.

4. **Metadata header extraction failures**: The `where` clause filtering depends on correctly parsing `[COURSE: CSC XXX]` from each document's normalized header. If a file was preprocessed with a typo, wrong bracket style, or missing field, that document is stored in ChromaDB with no `COURSE` metadata — and the filter silently returns zero results for it, making the entire document unretrievable via course-specific queries. Mitigation: validate all metadata fields at ingestion time and log any document missing `COURSE`, `SOURCE`, or `DATE` before they enter the vector store.

5. **Sparse RMP profiles producing false confidence**: A professor with only 2–3 reviews has very thin retrieval signal. If all 3 reviews agree ("great professor"), the LLM will generate a confident-sounding answer from a statistically tiny sample. A student acting on that response has no way to know it's based on 3 reviews rather than 30. Mitigation: store review count as a metadata field on each RMP chunk; in the grounded system prompt, instruct the LLM to qualify answers when the retrieved source has low review volume.

---

## Architecture

```
documents/discord/*.md   documents/rmp/*.md   documents/catalog/*.md   documents/syllabi/*.{txt,pdf}
         │                      │                      │                          │
         └──────────────────────┴──────────────────────┴──────────────────────────┘
                                                 │
                                                 ▼
                                    ┌─────────────────────┐
                                    │  Stage 1: Ingestion │  walk all 4 corpus folders
                                    │  load_documents()   │  pdfplumber for .pdf syllabi
                                    └──────────┬──────────┘  parse [COURSE/SOURCE/DATE] headers
                                               │             validate min character threshold
                                               │             output: [{text, source, metadata}, ...]
                                               ▼
                                    ┌─────────────────────┐
                                    │  Stage 2: Chunking  │  Discord: split on "---" blocks
                                    │  chunk_documents()  │  RMP: split per individual review
                                    └──────────┬──────────┘  Catalog: split on "##" headings
                                               │             Syllabi: recursive ("##" → "\n\n" →
                                               │               "\n" → char), 400-token cap,
                                               │               50-token overlap on fallback splits
                                               │             output: [{text, source, chunk_id,
                                               │                       metadata}, ...]
                                               ▼
                                    ┌──────────────────────────┐
                                    │  Stage 3: Embed + Store  │  RMP + Discord: embed with
                                    │  build_vector_store()    │    metadata prefix string
                                    └──────────┬───────────────┘  ("Professor: X | Course: CSC XXX")
                                               │             all-MiniLM-L6-v2 via sentence-transformers
                                               │             store raw chunk text + COURSE/SOURCE/DATE
                                               │             metadata in persistent .chroma/ collection
                                               │
                                      query at runtime
                                               │
                                               ▼
                                    ┌─────────────────────┐
                                    │  Stage 4: Retrieval │  detect if query is course-specific
                                    │  retrieve()         │  apply where={"COURSE": "CSC XXX"} if so
                                    └──────────┬──────────┘  k=3 for factual/grading queries
                                               │             k=7 for opinion/multi-year queries
                                               │             output: top-k chunks with metadata
                                               ▼
                                    ┌─────────────────────┐
                                    │  Stage 5: Generation│  groq: llama-3.1-8b-instant
                                    │  generate()         │  context block labeled by source filename
                                    └─────────────────────┘  grounded system prompt: cite sources,
                                               │             qualify answers when review volume is low,
                                               │             refuse out-of-scope questions
                                               ▼
                                      CLI output to user
```

---

## AI Tool Plan

<!-- For each part of the pipeline below, describe:
     - Which AI tool you plan to use (Claude, Copilot, ChatGPT, etc.)
     - What you'll give it as input (which sections of this planning.md, which requirements)
     - What you expect it to produce
     - How you'll verify the output matches your spec

     "I'll use AI to help me code" is not a plan.
     "I'll give Claude my Chunking Strategy section and ask it to implement chunk_text()
     with my specified chunk size and overlap" is a plan. -->

**Milestone 3 — Ingestion and chunking:**
- Tool: Claude Code
- Input: the Documents table and Chunking Strategy section of this planning.md, plus the file structure of `documents/`
- Expected output:
  - `load_documents()` that walks all four corpus folders (`discord/`, `syllabi/`, `rmp/`, `catalog/`) and returns `[{text, source, metadata}]`; parses `[COURSE: ...]`, `[SOURCE: ...]`, `[DATE: ...]` header fields into the metadata dict at load time; uses `pdfplumber` for `.pdf` syllabi and validates that each parsed document exceeds a minimum character threshold before returning it
  - `chunk_documents()` with per-source splitting logic: `---` blocks for Discord, individual review blocks for RMP, `##` headings for catalog, and recursive splitting (`##` → `\n\n` → `\n` → character fallback) for syllabi; 400-token cap with 50-token overlap on fallback splits
- Verification: print the first 5 chunks per source type and their metadata; confirm no chunk exceeds 500 tokens; confirm that any PDF producing under 200 characters is flagged in the log

**Milestone 4 — Embedding and retrieval:**
- Tool: Claude Code
- Input: Retrieval Approach section of this planning.md, plus the chunk output format from Milestone 3
- Expected output:
  - `build_vector_store()` that embeds all chunks with `all-MiniLM-L6-v2` using metadata-prefixed strings for RMP and Discord chunks (`"Professor: [name] | Course: CSC XXX | [text]"`), stores embeddings and raw chunk text in a persistent ChromaDB collection with `COURSE`, `SOURCE`, and `DATE` metadata fields
  - `retrieve()` that detects whether a query is course-specific, applies a `where={"COURSE": "<course number>"}` filter when it is, and returns top-k chunks (k=7 for opinion/multi-year queries, k=3 for factual/grading queries) with full source metadata
- Verification: run 3 of the 5 evaluation questions through `retrieve()` only (no LLM); inspect returned chunks manually to confirm they are from the correct course; run one cross-course query without a filter to confirm it works

**Milestone 5 — Generation and interface:**
- Tool: Claude Code
- Input: grounded system prompt from this planning.md, Groq API docs, the `retrieve()` output format
- Expected output: `generate()` that builds a context block from retrieved chunks labeled by source filename, sends to `llama-3.1-8b-instant` with a grounding system prompt that instructs the LLM to qualify answers when review volume is low; a `while True` CLI loop as the query interface
- Verification: run all 5 evaluation questions end-to-end; check that responses cite source filenames; ask one out-of-scope question and confirm the system refuses rather than hallucinating; ask about a professor with few reviews and confirm the response includes a qualification
