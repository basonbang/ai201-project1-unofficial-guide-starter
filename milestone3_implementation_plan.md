# Milestone 3 Implementation Contract

## Purpose

This document records the decisions made before implementing normalized ingestion,
source-aware chunking, validation, and vector-store rebuild behavior. It is the
implementation and test contract for this milestone.

## Data Contract

Each loader returns documents in this shape:

```python
{
    "text": raw_document_text,
    "source": filename,
    "metadata": {
        "source_type": "discord" | "rmp" | "catalog" | "syllabus",
        "course": "CSC ###" | "CSC ###GW" | "Multiple" | None,
        # Optional scalar fields when source data provides them:
        "date": str | None,
        "professor": str | None,
        "school": str | None,
        "overall": str | None,
        "url": str | None,
        "title": str | None,
    },
}
```

- Metadata keys are lowercase.
- The loader directory is authoritative for `source_type`. A source header is
  validation only; a conflict is an aggregated ingestion error.
- `source_type` is required. It uses only `discord`, `rmp`, `catalog`, or
  `syllabus`.
- `course` is required for catalog and syllabus documents. Discord and RMP
  documents may use `Multiple`; each Discord thread or RMP review attempts to
  override it.
- Missing optional source values remain `None` in memory.
- Document and query course normalization accepts case-insensitive `CS` or
  `CSC`, optional whitespace, three digits, and the supported `GW` suffix. It
  emits `CSC ###` or `CSC ###GW`; all other input returns `None`. RMP review
  overrides remain restricted to `CSC ###` or `None`.
- Ingestion collects all metadata errors and raises one summary after all
  documents are examined, before chunking begins.

## Chunk Contract

Each produced chunk has this shape:

```python
{
    "text": raw_chunk_text,
    "source": filename,
    "chunk_id": "filename.md::0003",
    "metadata": {
        "source_type": "discord",
        "course": "CSC 648",
        "chunk_index": 3,
        # Optional source-specific fields
    },
}
```

- `chunk_index` resets to zero for every source document and is encoded in the
  deterministic `chunk_id`.
- Re-running chunking on unchanged inputs must produce the same chunk IDs in the
  same order.
- `text` stays source-faithful. Metadata/header text is removed from Discord and
  RMP chunks after extraction; their blocks inherit the header metadata.
- Split Discord and RMP only on separator lines matching
  `(?m)^\s*---\s*$`, never on arbitrary hyphens in content.

### Discord

- One standalone `---` block is one atomic thread chunk, with no overlap.
- Preserve noisy or off-topic thread blocks for later retrieval evaluation.
- Oversized threads use the recursive syllabus fallbacks. Every resulting
  subchunk retains the original `**Thread**` heading.
- In cross-course files, a `Course(s):` thread tag with one valid course
  overrides inherited metadata. A non-CS or `general` tag skips the thread and
  records its thread ID and reason. Multiple valid tags keep the thread with
  `course=None` and an in-memory-only `course_mentions` list. Ambiguous or
  malformed tags keep the inherited specific course, otherwise `None`, and
  produce a warning.

### Rate My Professor

- One standalone `---` block is one raw review chunk, with no overlap.
- Review-level course and date override inherited document metadata.
- An invalid review course does not discard the review: set `course` to `None`
  in memory and omit it from Chroma metadata.
- Reviews remain atomic even when their embedding input exceeds model capacity.
  Raw Chroma text remains complete.

### Catalog

- Parse the preamble for metadata, including `title`; do not emit it as a
  retrieval chunk unless it has substantive content.
- Split content on `##` sections and keep the heading in the chunk text.
- For an oversized section, split the body by `\n\n`, then `\n`, then fixed
  character windows without overlap. Prepend the section heading to every
  subchunk and count that heading within the `CHUNK_SIZE` budget.

### Syllabus

- If a block fits `CHUNK_SIZE`, keep it whole.
- Otherwise try `##`, then `\n\n`, then `\n`; a separator that yields one part
  is ignored and the next fallback is tried.
- Semantic splits do not overlap.
- Fixed-window fallback uses `CHUNK_OVERLAP`, prefers a nearby whitespace
  boundary, and hard-splits only when no suitable whitespace exists. The
  algorithm must always make forward progress.

## Validation Contract

`validate_chunks()` returns a report with separate `errors` and `warnings`.
The vector store may be built only when `errors` is empty.

Errors include:

- empty, separator-only, or header-only chunks;
- unknown or missing `source_type`;
- missing course for catalog or syllabus chunks;
- malformed RMP review chunks;
- raw document metadata still leading a chunk when it should have been removed;
- Chroma-invalid metadata values (`None`, lists, dicts) after metadata
  flattening.

Warnings include:

- chunk count and min/median/max length by source type;
- tiny chunks under 30 characters;
- oversized non-atomic chunks;
- permitted oversized RMP reviews;
- embedding-truncated chunk IDs;
- catalog subchunks without their heading;
- Discord chunks without `**Thread**` where applicable;
- evidence of a giant PDF blob or mid-word split outside the final fallback.

The report also verifies RMP one-review-per-chunk behavior, `CSC ###` or `None`
for RMP review courses, catalog heading behavior, and stable IDs across two
chunking runs.

## Vector Store and Retrieval Contract

- Build a separate embedding string from each chunk. For Discord and RMP, add a
  metadata prefix such as `Professor: X | Course: CSC 648 | Source: discord`.
  Store only raw chunk text as the Chroma document.
- Inspect the loaded SentenceTransformer at runtime for its effective maximum
  sequence length. Do not hard-code a model limit.
- Report count and IDs of embedding inputs that exceed the runtime limit. Do
  not mutate raw chunk text.
- Flatten metadata for Chroma. Store `source_file`, `source_type`, `course`,
  `chunk_index`, and populated optional scalar fields. Omit `None` values.
- Rebuild the named collection by deleting it and recreating it from the exact
  validated chunk set; do not skip embedding merely because a collection exists.
- For a query containing a valid explicit course code, normalize it and use
  `where={"course": "CSC ###"}` or `where={"course": "CSC ###GW"}`.
  Otherwise query across courses.

## Tests

Add pytest fixture-based tests that do not require Groq, a model download, or a
real persistent Chroma database. Cover:

- course normalization and metadata/header parsing;
- directory/header source-type conflicts and aggregated errors;
- standalone separator recognition;
- each source-specific chunking rule and heading preservation;
- RMP course/date override and invalid-course retention;
- final fallback whitespace and hard-boundary behavior;
- validation error/warning classification and Chroma metadata flattening;
- deterministic chunk IDs and order across repeated runs;
- embedding prefix construction, runtime truncation reporting, collection
  rebuild behavior, and explicit-course retrieval filtering using fakes.

## Commit Plan

1. `Normalize ingestion metadata`: loader contract, source/header validation,
   course normalization, tests, and this planning documentation.
2. `Implement source-aware chunking`: chunk helpers, source chunkers, validation
   report, and chunking tests.
3. `Rebuild vector store deterministically`: embedding-only prefixes, runtime
   truncation reporting, flattened Chroma metadata, course-filtered retrieval,
   and tests.
