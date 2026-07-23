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

- **Discord** — extract and remove the document header, then split on standalone separator lines using `(?m)^\s*---\s*$`. Each block is one reply chain — a semantically atomic unit (question + responses). No overlap is applied between blocks. Oversized threads are recursively split with the syllabus fallbacks and retain their `**Thread**` heading in every subchunk. In cross-course files, a single valid thread-level `Course(s):` tag overrides document metadata; general/non-CS tags are skipped and reported, while multi-course tags remain cross-course with `course=None`.
- **RMP** — extract and remove the document header, then split individual reviews on standalone separator lines. Each review is an atomic raw chunk; its review-level course and date override document metadata when parseable. An unparseable review course is stored as `None` in memory and omitted from Chroma metadata. RMP reviews are not chunked further even when their embedding input is truncated by the encoder.
- **Catalog** — use the preamble only for metadata (including course title) and split content on `##` headings. The heading remains in each chunk. If a section exceeds the cap, recursively split its body on `\n\n`, then `\n`, then character windows with no overlap, prepending the heading to every subchunk within the same size budget.
- **Syllabi** — recursively split using `##`, `\n\n`, `\n`, then fixed character windows. A semantic separator is used only when it produces multiple parts, and semantic splits use no overlap. Character-window fallback uses the configured overlap and prefers a nearby whitespace boundary before a hard split.

The character cap keeps catalog and syllabus chunks compact, but embedding limits are inspected on the loaded model at runtime rather than hard-coded. The pipeline reports every truncated embedding input and its chunk ID; raw Chroma documents are never truncated.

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

**Metadata filtering:** In-memory documents use lowercase metadata keys. Chroma receives flattened scalar metadata with `source_file`, `source_type`, `course`, and any populated optional fields; `None`, lists, and dicts are omitted. The canonical source types are `discord`, `rmp`, `catalog`, and `syllabus`.

- For a query containing an explicit valid course code, a `where` clause (e.g., `{"course": "CSC 648"}`) is applied. Course normalization accepts case-insensitive `CS` or `CSC`, optional whitespace, three digits, and the supported `GW` suffix, returning `CSC ###` or `CSC ###GW`. Queries without a valid code intentionally omit the filter.
- For cross-course queries ("which upper-division courses have the heaviest workload?"), the filter is omitted intentionally.

**Metadata prefix embedding:** RMP and Discord chunks are embedded with a prepended context string — `"Professor: [name] | Course: CSC XXX | [text]"` — so the vector itself is shaped by the course and professor name. The stored Chroma document remains raw chunk text; only the embedding input includes the prefix. The vector store is rebuilt from the validated chunk set by deleting and recreating the named collection, preventing stale embeddings from surviving source or chunking changes.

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

2. **Professor name and course nickname OOV collisions**: Students refer to courses by number only ("648"), by nickname ("softeng"), or by professor last name ("Souza's class"). The `all-MiniLM-L6-v2` model has no course-specific vocabulary — "Souza" and "Bierman" are treated as opaque tokens with no semantic neighborhood. A query like "is Souza's 648 worth it?" may retrieve chunks about a different Souza course or miss the right ones entirely. Mitigation: apply a `where={"course": "<detected course number>"}` filter only when an explicit valid course code is present, and prepend professor name and course number to RMP/Discord chunk embeddings so the vector itself carries that signal.

3. **pdfplumber failing to parse syllabus PDFs**: pdfplumber extracts the text layer of a PDF — it cannot read scanned images or PDFs where text is embedded as vector graphics. Some professor syllabi may be scanned documents or exported from tools that produce non-standard text encoding. The result is an empty or garbled string that gets ingested as a near-empty chunk, which retrieves for almost any query and poisons context. Mitigation: after ingestion, check each parsed document's character count against a minimum threshold (e.g., under 200 characters for a document expected to be 1–5 pages is a red flag); log and skip files that fail the check rather than ingesting garbage.

4. **Metadata header extraction failures**: Filtering depends on correctly normalized `course` metadata. The directory determines `source_type`; a conflicting source header is an ingestion error rather than an override. Ingestion aggregates all metadata errors before failing, and chunk validation blocks vector-store writes for malformed or Chroma-invalid chunks. Optional fields may be absent in source data and are represented as `None` in memory before being omitted from Chroma metadata.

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
                                               │             store raw chunk text + flattened lowercase
                                               │             metadata in persistent .chroma/ collection
                                               │
                                      query at runtime
                                               │
                                               ▼
                                    ┌─────────────────────┐
                                    │  Stage 4: Retrieval │  detect if query is course-specific
                                    │  retrieve()         │  apply where={"course": "CSC XXX"} if so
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
  - `build_vector_store()` that embeds all chunks with `all-MiniLM-L6-v2` using metadata-prefixed strings for RMP and Discord chunks (`"Professor: [name] | Course: CSC XXX | [text]"`), stores embeddings and raw chunk text in a rebuilt persistent ChromaDB collection with flattened lowercase metadata fields
  - `retrieve()` that detects whether a query is course-specific, applies a `where={"COURSE": "<course number>"}` filter when it is, and returns top-k chunks (k=7 for opinion/multi-year queries, k=3 for factual/grading queries) with full source metadata
- Verification: run 3 of the 5 evaluation questions through `retrieve()` only (no LLM); inspect returned chunks manually to confirm they are from the correct course; run one cross-course query without a filter to confirm it works

**Milestone 5 — Generation and interface:**
- Tool: Claude Code
- Input: grounded system prompt from this planning.md, Groq API docs, the `retrieve()` output format
- Expected output: `generate()` that builds a context block from retrieved chunks labeled by source filename, sends to `llama-3.1-8b-instant` with a grounding system prompt that instructs the LLM to qualify answers when review volume is low; a `while True` CLI loop as the query interface
- Verification: run all 5 evaluation questions end-to-end; check that responses cite source filenames; ask one out-of-scope question and confirm the system refuses rather than hallucinating; ask about a professor with few reviews and confirm the response includes a qualification
