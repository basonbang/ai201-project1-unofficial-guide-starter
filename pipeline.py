import os
import re
import glob
import statistics
from pathlib import Path

import pdfplumber
import docx
import chromadb
from chromadb.errors import NotFoundError
from sentence_transformers import SentenceTransformer
from groq import Groq
from dotenv import load_dotenv

load_dotenv()

CHROMA_PATH = ".chroma"
COLLECTION_NAME = "unofficial_guide"
EMBEDDING_MODEL = "all-MiniLM-L6-v2"
CHUNK_SIZE = 1600   # characters (~400 tokens)
CHUNK_OVERLAP = 200  # characters (~50 tokens)
TOP_K = 5
GROQ_MODEL = "llama-3.1-8b-instant"

SOURCE_TYPES = {"discord", "rmp", "catalog", "syllabus"}
METADATA_FIELDS = (
    "course",
    "source_type",
    "date",
    "professor",
    "school",
    "overall",
    "url",
    "title",
)
HEADER_SOURCE_TYPES = {
    "discord": "discord",
    "rmp": "rmp",
    "ratemyprofessor": "rmp",
    "catalog": "catalog",
    "sfsucoursecatalog": "catalog",
    "syllabus": "syllabus",
}

SYSTEM_PROMPT = """You are the Unofficial Guide for SFSU CS courses. \
Answer the student's question using ONLY the information in the retrieved \
excerpts provided below. Each excerpt is labeled with its source file. \
Cite the source filename in your answer (e.g. "According to csc648_discord.md, ..."). \
If the excerpts do not contain enough information to answer the question, respond \
with exactly: "I don't have enough information in my documents to answer that." \
Do not use any outside knowledge."""


# ---------------------------------------------------------------------------
# Stage 1: Ingestion
# ---------------------------------------------------------------------------


class IngestionValidationError(ValueError):
    """Raised after ingestion finds one or more invalid document metadata fields."""


def normalize_course_code(value: str | None) -> str | None:
    """Return a canonical CSC course code for a supported source representation."""
    if not value:
        return None

    match = re.search(
        r"(?<![A-Za-z0-9])(?:CSC|CS)\s*(\d{3})(GW)?(?![A-Za-z0-9])",
        value,
        re.IGNORECASE,
    )
    if not match:
        return None
    suffix = "GW" if match.group(2) else ""
    return f"CSC {match.group(1)}{suffix}"


def _empty_metadata(source_type: str) -> dict:
    if source_type not in SOURCE_TYPES:
        raise ValueError(f"Unknown source type: {source_type}")

    metadata = {field: None for field in METADATA_FIELDS}
    metadata["source_type"] = source_type
    return metadata


def _header_fields(text: str) -> dict[str, str]:
    first_line = text.splitlines()[0] if text else ""
    return {
        key.lower(): value.strip()
        for key, value in re.findall(r"\[([A-Z_]+):\s*([^\]]*)\]", first_line)
    }


def _normalized_header_source(value: str | None) -> str | None:
    if value is None:
        return None
    key = re.sub(r"[^a-z0-9]+", "", value.lower())
    return HEADER_SOURCE_TYPES.get(key)


def _validate_header_source(
    source_file: str,
    source_type: str,
    header_source: str | None,
    errors: list[str],
) -> None:
    normalized_header_source = _normalized_header_source(header_source)
    if header_source is None:
        return
    if normalized_header_source != source_type:
        errors.append(
            f"{source_file}: header source {header_source!r} does not match "
            f"directory source type {source_type!r}"
        )


def _set_course(
    metadata: dict,
    raw_course: str | None,
    source_type: str,
    source_file: str,
    errors: list[str],
) -> None:
    if source_type in {"discord", "rmp"} and raw_course and raw_course.strip().lower() == "multiple":
        metadata["course"] = "Multiple"
        return

    metadata["course"] = normalize_course_code(raw_course)
    if metadata["course"] is None:
        errors.append(f"{source_file}: missing or invalid course metadata")

def _read_text(path: str) -> str:
    with open(path, encoding="utf-8", errors="ignore") as f:
        return f.read()


def _load_discord(docs_root: str, errors: list[str]) -> list[dict]:
    docs = []
    for path in sorted(glob.glob(os.path.join(docs_root, "discord/*.md"))):
        text = _read_text(path)
        source_file = Path(path).name
        fields = _header_fields(text)
        metadata = _empty_metadata("discord")
        _set_course(metadata, fields.get("course"), "discord", source_file, errors)
        metadata["date"] = fields.get("date")
        _validate_header_source(source_file, "discord", fields.get("source"), errors)
        docs.append({"text": text, "source": source_file, "metadata": metadata})
    print(f"[Ingestion] discord: {len(docs)} files")
    return docs


def _load_rmp(docs_root: str, errors: list[str]) -> list[dict]:
    docs = []
    for path in sorted(glob.glob(os.path.join(docs_root, "rmp/*.md"))):
        if Path(path).name == "README.md":
            continue
        text = _read_text(path)
        source_file = Path(path).name
        fields = _header_fields(text)
        metadata = _empty_metadata("rmp")
        _set_course(metadata, fields.get("course"), "rmp", source_file, errors)
        metadata.update(
            {
                "date": fields.get("date"),
                "professor": fields.get("professor"),
                "school": fields.get("school"),
                "overall": fields.get("overall"),
            }
        )
        _validate_header_source(source_file, "rmp", fields.get("source"), errors)
        docs.append({"text": text, "source": source_file, "metadata": metadata})
    print(f"[Ingestion] rmp: {len(docs)} files")
    return docs


def _catalog_fields(text: str) -> dict[str, str]:
    fields = {}
    for field in ("COURSE", "SOURCE", "URL"):
        match = re.search(rf"^{field}:\s*(.+)$", text, re.MULTILINE)
        if match:
            fields[field.lower()] = match.group(1).strip()

    title_match = re.search(r"^#\s+(.+)$", text, re.MULTILINE)
    if title_match:
        fields["title"] = title_match.group(1).strip()
    return fields


def _load_catalog(docs_root: str, errors: list[str]) -> list[dict]:
    docs = []
    for path in sorted(glob.glob(os.path.join(docs_root, "catalog/*.md"))):
        if Path(path).name == "manifest.md":
            continue
        text = _read_text(path)
        source_file = Path(path).name
        fields = _catalog_fields(text)
        metadata = _empty_metadata("catalog")
        _set_course(metadata, fields.get("course"), "catalog", source_file, errors)
        metadata.update({"url": fields.get("url"), "title": fields.get("title")})
        _validate_header_source(source_file, "catalog", fields.get("source"), errors)
        docs.append({"text": text, "source": source_file, "metadata": metadata})
    print(f"[Ingestion] catalog: {len(docs)} files")
    return docs


def _extract_pdf_text(path: str) -> str:
    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def _extract_docx_text(path: str) -> str:
    document = docx.Document(path)
    return "\n".join(p.text for p in document.paragraphs if p.text.strip())


def _load_syllabi(docs_root: str, errors: list[str]) -> list[dict]:
    docs = []
    paths = sorted(
        glob.glob(os.path.join(docs_root, "syllabi/*.pdf"))
        + glob.glob(os.path.join(docs_root, "syllabi/*.docx"))
        + glob.glob(os.path.join(docs_root, "syllabi/*.txt"))
    )
    for path in paths:
        if path.endswith(".pdf"):
            text = _extract_pdf_text(path)
        elif path.endswith(".docx"):
            text = _extract_docx_text(path)
        else:
            text = _read_text(path)

        source_file = Path(path).name
        fields = _header_fields(text)
        metadata = _empty_metadata("syllabus")
        _set_course(
            metadata,
            fields.get("course") or source_file,
            "syllabus",
            source_file,
            errors,
        )
        metadata["date"] = fields.get("date")
        _validate_header_source(source_file, "syllabus", fields.get("source"), errors)
        docs.append({"text": text, "source": source_file, "metadata": metadata})
    print(f"[Ingestion] syllabi: {len(docs)} files")
    return docs


def load_documents(docs_root: str = "documents") -> list[dict]:
    errors: list[str] = []
    documents = []
    documents += _load_discord(docs_root, errors)
    documents += _load_rmp(docs_root, errors)
    documents += _load_catalog(docs_root, errors)
    documents += _load_syllabi(docs_root, errors)
    if errors:
        raise IngestionValidationError(
            "Ingestion metadata validation failed:\n- " + "\n- ".join(errors)
        )
    print(f"[Ingestion] Loaded {len(documents)} documents")
    return documents


# ---------------------------------------------------------------------------
# Stage 2: Chunking
# ---------------------------------------------------------------------------

SEPARATOR_LINE_RE = re.compile(r"(?m)^\s*---\s*$")
CATALOG_HEADING_RE = re.compile(r"(?m)^##\s+.+$")
THREAD_COURSE_RE = re.compile(r"^\*\*Thread\*\*.*?Course\(s\):\s*(.+)$", re.MULTILINE)
RMP_REVIEW_RE = re.compile(
    r"^\*\*Review\*\*\s+\[([^\]]+)\]\s+-\s+Course:\s*([^|\n]+)",
    re.MULTILINE,
)
WHITESPACE_LOOKBACK = 200


class ChunkValidationError(ValueError):
    """Raised when chunk validation finds errors that would corrupt retrieval."""


def normalize_rmp_course(value: str | None) -> str | None:
    """Normalize the intentionally stricter CSC ### format used by RMP reviews."""
    if not value:
        return None
    match = re.search(
        r"(?<![A-Za-z0-9])(?:CSC|CS)[\s-]*(\d{3})(?![A-Za-z0-9])",
        value,
        re.IGNORECASE,
    )
    return f"CSC {match.group(1)}" if match else None


def _new_chunk_report() -> dict:
    return {
        "errors": [],
        "warnings": [],
        "skipped_threads": [],
        "hard_splits": [],
        "stats": {},
    }


def _strip_metadata_header(text: str) -> str:
    lines = text.splitlines()
    if lines and lines[0].startswith("## ["):
        return "\n".join(lines[1:]).lstrip()
    return text.strip()


def _split_separator_blocks(text: str) -> list[str]:
    return [block.strip() for block in SEPARATOR_LINE_RE.split(text) if block.strip()]


def _split_heading_parts(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?m)(?=^##\s)", text) if part.strip()]


def _split_paragraphs(text: str) -> list[str]:
    return [part.strip() for part in text.split("\n\n") if part.strip()]


def _split_lines(text: str) -> list[str]:
    return [part.strip() for part in text.splitlines() if part.strip()]


def _pack_parts(parts: list[str], size: int, separator: str) -> list[str]:
    packed = []
    current = ""
    for part in parts:
        candidate = f"{current}{separator}{part}" if current else part
        if current and len(candidate) > size:
            packed.append(current)
            current = part
        else:
            current = candidate
    if current:
        packed.append(current)
    return packed


def _fixed_windows(text: str, size: int, overlap: int, report: dict, source: str) -> list[str]:
    chunks = []
    start = 0
    while start < len(text):
        hard_end = min(start + size, len(text))
        end = hard_end
        if hard_end < len(text):
            search_start = max(start + 1, hard_end - WHITESPACE_LOOKBACK)
            boundary = max(text.rfind(" ", search_start, hard_end), text.rfind("\n", search_start, hard_end))
            if boundary > start:
                end = boundary
            else:
                report["hard_splits"].append({"source_file": source, "offset": hard_end})

        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= len(text):
            break

        next_start = end - overlap
        if next_start <= start:
            next_start = start + 1
        start = next_start
    return chunks


def _recursive_split(
    text: str,
    size: int,
    overlap: int,
    report: dict,
    source: str,
    splitter_index: int = 0,
) -> list[str]:
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []

    splitters = (
        (_split_heading_parts, "\n\n"),
        (_split_paragraphs, "\n\n"),
        (_split_lines, "\n"),
    )
    for index in range(splitter_index, len(splitters)):
        split_fn, separator = splitters[index]
        parts = split_fn(text)
        if len(parts) <= 1:
            continue

        result = []
        for part in _pack_parts(parts, size, separator):
            if len(part) <= size:
                result.append(part)
            else:
                result.extend(_recursive_split(part, size, overlap, report, source, index + 1))
        return result

    return _fixed_windows(text, size, overlap, report, source)


def _split_with_repeated_heading(
    text: str,
    heading: str,
    report: dict,
    source: str,
    overlap: int,
) -> list[str]:
    heading = heading.strip()
    body = text[len(heading):].lstrip()
    if len(text) <= CHUNK_SIZE:
        return [text.strip()]
    if len(heading) >= CHUNK_SIZE:
        report["errors"].append(f"{source}: heading exceeds CHUNK_SIZE")
        return [heading]

    prefix = f"{heading}\n\n"
    body_size = CHUNK_SIZE - len(prefix)
    body_parts = _recursive_split(body, body_size, overlap, report, source)
    return [f"{prefix}{part}".strip() for part in body_parts]


def _find_course_mentions(value: str) -> list[str]:
    mentions = []
    pattern = re.compile(r"(?<![A-Za-z0-9])(?:CSC|CS)[\s-]*\d{3}(?:GW)?(?![A-Za-z0-9])", re.IGNORECASE)
    for match in pattern.finditer(value):
        normalized = normalize_course_code(match.group(0))
        if normalized and normalized not in mentions:
            mentions.append(normalized)
    return mentions


def _thread_id(block: str) -> str:
    return block.splitlines()[0].strip() if block.splitlines() else "unknown thread"


def _discord_block_metadata(block: str, inherited: dict, source: str, report: dict) -> dict | None:
    metadata = inherited.copy()
    match = THREAD_COURSE_RE.search(block)
    if not match:
        if metadata.get("course") == "Multiple":
            metadata["course"] = None
            report["warnings"].append(f"{source}: {_thread_id(block)} has no Course(s) tag")
        return metadata

    raw_tag = match.group(1).strip()
    mentions = _find_course_mentions(raw_tag)
    if len(mentions) == 1:
        metadata["course"] = mentions[0]
        metadata["course_mentions"] = mentions
        return metadata
    if len(mentions) > 1:
        metadata["course"] = None
        metadata["course_mentions"] = mentions
        return metadata

    if re.match(r"general\b", raw_tag, re.IGNORECASE):
        report["skipped_threads"].append(
            {"source_file": source, "thread_id": _thread_id(block), "reason": "general/non-CS course tag"}
        )
        return None

    if re.search(r"\b(?:CSC|CS)\b", raw_tag, re.IGNORECASE):
        if metadata.get("course") == "Multiple":
            metadata["course"] = None
        report["warnings"].append(f"{source}: {_thread_id(block)} has malformed Course(s) tag {raw_tag!r}")
        return metadata

    report["skipped_threads"].append(
        {"source_file": source, "thread_id": _thread_id(block), "reason": f"non-CS course tag: {raw_tag}"}
    )
    return None


def _chunk_discord(doc: dict, report: dict) -> list[tuple[str, dict]]:
    source = doc["source"]
    inherited = doc["metadata"].copy()
    blocks = _split_separator_blocks(_strip_metadata_header(doc["text"]))
    chunks = []
    for block in blocks:
        if not block.startswith("**Thread**"):
            report["warnings"].append(f"{source}: skipped non-thread Discord preamble")
            continue
        metadata = _discord_block_metadata(block, inherited, source, report)
        if metadata is None:
            continue
        heading = block.splitlines()[0]
        if len(block) > CHUNK_SIZE:
            parts = _split_with_repeated_heading(block, heading, report, source, CHUNK_OVERLAP)
        else:
            parts = [block]
        chunks.extend((part, metadata.copy()) for part in parts)
    return chunks


def _chunk_rmp(doc: dict, report: dict) -> list[tuple[str, dict]]:
    source = doc["source"]
    inherited = doc["metadata"].copy()
    chunks = []
    for block in _split_separator_blocks(_strip_metadata_header(doc["text"])):
        metadata = inherited.copy()
        match = RMP_REVIEW_RE.search(block)
        if match:
            metadata["date"] = match.group(1).strip()
            metadata["course"] = normalize_rmp_course(match.group(2).strip())
        else:
            report["errors"].append(f"{source}: RMP block is missing a valid review header")
        chunks.append((block, metadata))
    return chunks


def _chunk_catalog(doc: dict, report: dict) -> list[tuple[str, dict]]:
    source = doc["source"]
    sections = _split_heading_parts(doc["text"])
    chunks = []
    for section in sections:
        heading_match = CATALOG_HEADING_RE.search(section)
        if not heading_match:
            continue
        heading = heading_match.group(0).strip()
        if not section[len(heading):].strip():
            report["errors"].append(f"{source}: catalog section {heading!r} has no body")
            continue
        metadata = doc["metadata"].copy()
        metadata["section"] = heading[3:].strip()
        for part in _split_with_repeated_heading(section, heading, report, source, overlap=0):
            chunks.append((part, metadata.copy()))
    return chunks


def _chunk_syllabus(doc: dict, report: dict) -> list[tuple[str, dict]]:
    parts = _recursive_split(doc["text"], CHUNK_SIZE, CHUNK_OVERLAP, report, doc["source"])
    return [(part, doc["metadata"].copy()) for part in parts]


def _build_chunks(documents: list[dict], report: dict) -> list[dict]:
    chunks = []
    chunkers = {
        "discord": _chunk_discord,
        "rmp": _chunk_rmp,
        "catalog": _chunk_catalog,
        "syllabus": _chunk_syllabus,
    }
    for doc in documents:
        source = doc["source"]
        source_type = doc["metadata"].get("source_type")
        chunker = chunkers.get(source_type)
        if chunker is None:
            report["errors"].append(f"{source}: unknown source type {source_type!r}")
            continue

        for chunk_index, (text, metadata) in enumerate(chunker(doc, report)):
            metadata["chunk_index"] = chunk_index
            chunks.append(
                {
                    "text": text.strip(),
                    "source": source,
                    "chunk_id": f"{source}::{chunk_index:04d}",
                    "metadata": metadata,
                }
            )
    return chunks


def validate_chunks(chunks: list[dict], documents: list[dict] | None = None, report: dict | None = None) -> dict:
    report = report if report is not None else _new_chunk_report()
    lengths_by_source = {}
    for chunk in chunks:
        text = chunk["text"].strip()
        metadata = chunk["metadata"]
        source_type = metadata.get("source_type")
        lengths_by_source.setdefault(source_type, []).append(len(text))

        if not text or SEPARATOR_LINE_RE.fullmatch(text):
            report["errors"].append(f"{chunk['chunk_id']}: empty or separator-only chunk")
        if len(text) < 30:
            report["warnings"].append(f"{chunk['chunk_id']}: tiny chunk ({len(text)} chars)")
        if source_type not in SOURCE_TYPES:
            report["errors"].append(f"{chunk['chunk_id']}: missing or invalid source_type")
        if source_type in {"catalog", "syllabus"} and not metadata.get("course"):
            report["errors"].append(f"{chunk['chunk_id']}: missing required course metadata")
        if source_type == "discord" and not metadata.get("course"):
            report["warnings"].append(f"{chunk['chunk_id']}: no exact course filter metadata")
        if isinstance(metadata.get("course_mentions"), dict):
            report["errors"].append(f"{chunk['chunk_id']}: course_mentions must not be a dict")
        if any(isinstance(value, dict) for value in metadata.values()):
            report["errors"].append(f"{chunk['chunk_id']}: nested metadata is not Chroma-compatible")

        if source_type != "rmp" and len(text) > CHUNK_SIZE:
            report["warnings"].append(f"{chunk['chunk_id']}: exceeds CHUNK_SIZE ({len(text)} chars)")
        if source_type in {"discord", "rmp"} and text.startswith("## ["):
            report["errors"].append(f"{chunk['chunk_id']}: raw document metadata remains in chunk text")
        if source_type == "catalog" and not text.startswith("## "):
            report["errors"].append(f"{chunk['chunk_id']}: catalog chunk does not start with a ## heading")
        if source_type == "discord" and not text.startswith("**Thread**"):
            report["warnings"].append(f"{chunk['chunk_id']}: Discord chunk does not start with **Thread**")
        if source_type == "rmp":
            if len(RMP_REVIEW_RE.findall(text)) != 1:
                report["errors"].append(f"{chunk['chunk_id']}: RMP chunk must contain exactly one review")
            course = metadata.get("course")
            if course is not None and normalize_rmp_course(course) != course:
                report["errors"].append(f"{chunk['chunk_id']}: RMP course must be CSC ### or None")

    for source_type, lengths in lengths_by_source.items():
        report["stats"][source_type] = {
            "count": len(lengths),
            "min": min(lengths),
            "median": statistics.median(lengths),
            "max": max(lengths),
        }

    if documents is not None:
        rerun_chunks = _build_chunks(documents, _new_chunk_report())
        if [chunk["chunk_id"] for chunk in chunks] != [chunk["chunk_id"] for chunk in rerun_chunks]:
            report["errors"].append("chunk IDs are not stable across repeated chunking")
    return report


def _print_chunk_report(report: dict) -> None:
    for source_type, stats in sorted(report["stats"].items()):
        print(
            f"[Chunking] {source_type}: {stats['count']} chunks "
            f"(min/median/max {stats['min']}/{stats['median']}/{stats['max']} chars)"
        )
    if report["skipped_threads"]:
        print(f"[Chunking] Skipped {len(report['skipped_threads'])} non-CS Discord threads")
    if report["warnings"]:
        print(f"[Chunking] {len(report['warnings'])} warnings recorded")


def chunk_documents(documents: list[dict], return_report: bool = False):
    report = _new_chunk_report()
    chunks = _build_chunks(documents, report)
    validate_chunks(chunks, documents, report)
    _print_chunk_report(report)
    if report["errors"]:
        raise ChunkValidationError("Chunk validation failed:\n- " + "\n- ".join(report["errors"]))

    print(f"[Chunking] Produced {len(chunks)} chunks")
    return (chunks, report) if return_report else chunks


# ---------------------------------------------------------------------------
# Stage 3: Embedding + Vector Store
# ---------------------------------------------------------------------------

def _embedding_text(chunk: dict) -> str:
    """Build the embed-only representation without changing the stored document text."""
    metadata = chunk["metadata"]
    if metadata.get("source_type") not in {"discord", "rmp"}:
        return chunk["text"]

    prefix_fields = (
        ("Professor", metadata.get("professor")),
        ("Course", metadata.get("course")),
        ("Source", metadata.get("source_type")),
    )
    prefix = " | ".join(f"{label}: {value}" for label, value in prefix_fields if value is not None)
    return f"{prefix}\n\n{chunk['text']}" if prefix else chunk["text"]


def _chroma_metadata(chunk: dict) -> dict:
    """Flatten scalar chunk metadata and intentionally omit unsupported values."""
    metadata = {"source_file": chunk["source"]}
    for key, value in chunk["metadata"].items():
        if value is None or isinstance(value, (list, dict)):
            continue
        if not isinstance(value, (str, int, float, bool)):
            raise ValueError(f"{chunk['chunk_id']}: unsupported Chroma metadata value for {key}")
        metadata[key] = value
    return metadata


def _get_tokenizer(model):
    tokenizer = getattr(model, "tokenizer", None)
    if tokenizer is not None:
        return tokenizer
    first_module = getattr(model, "_first_module", lambda: None)()
    return getattr(first_module, "tokenizer", None)


def _runtime_max_sequence_length(model) -> int | None:
    limits = []
    for value in (getattr(model, "max_seq_length", None),):
        if isinstance(value, int) and 0 < value < 1_000_000:
            limits.append(value)

    tokenizer = _get_tokenizer(model)
    tokenizer_limit = getattr(tokenizer, "model_max_length", None)
    if isinstance(tokenizer_limit, int) and 0 < tokenizer_limit < 1_000_000:
        limits.append(tokenizer_limit)

    first_module = getattr(model, "_first_module", lambda: None)()
    auto_model = getattr(first_module, "auto_model", None)
    model_limit = getattr(getattr(auto_model, "config", None), "max_position_embeddings", None)
    if isinstance(model_limit, int) and 0 < model_limit < 1_000_000:
        limits.append(model_limit)

    return min(limits) if limits else None


def _truncated_embedding_ids(model, embedding_texts: list[str], chunks: list[dict]) -> list[str]:
    tokenizer = _get_tokenizer(model)
    max_length = _runtime_max_sequence_length(model)
    if tokenizer is None or max_length is None:
        print("[Embedding] Could not inspect tokenizer limit; relying on model defaults")
        return []

    truncated_ids = []
    for text, chunk in zip(embedding_texts, chunks):
        tokenized = tokenizer(text, add_special_tokens=True, truncation=False)
        if len(tokenized["input_ids"]) > max_length:
            truncated_ids.append(chunk["chunk_id"])
    return truncated_ids


def _recreate_collection(client):
    try:
        client.delete_collection(COLLECTION_NAME)
        print(f"[Vector Store] Deleted existing {COLLECTION_NAME!r} collection")
    except (NotFoundError, ValueError):
        pass
    return client.create_collection(COLLECTION_NAME)


def build_vector_store(chunks: list[dict], client=None, model=None, return_report: bool = False):
    validation = validate_chunks(chunks)
    if validation["errors"]:
        raise ChunkValidationError("Vector store blocked by chunk validation:\n- " + "\n- ".join(validation["errors"]))

    client = client or chromadb.PersistentClient(path=CHROMA_PATH)
    collection = _recreate_collection(client)
    model = model or SentenceTransformer(EMBEDDING_MODEL)
    raw_texts = [chunk["text"] for chunk in chunks]
    embedding_texts = [_embedding_text(chunk) for chunk in chunks]
    ids = [chunk["chunk_id"] for chunk in chunks]
    metadatas = [_chroma_metadata(chunk) for chunk in chunks]
    truncated_ids = _truncated_embedding_ids(model, embedding_texts, chunks)
    embedding_report = {
        "runtime_max_sequence_length": _runtime_max_sequence_length(model),
        "truncated_chunk_ids": truncated_ids,
    }

    if truncated_ids:
        print(f"[Embedding] {len(truncated_ids)} inputs exceed the runtime token limit")

    print(f"[Embedding] Encoding {len(embedding_texts)} chunks with {EMBEDDING_MODEL}...")
    embeddings = model.encode(embedding_texts, show_progress_bar=True, batch_size=64)
    if hasattr(embeddings, "tolist"):
        embeddings = embeddings.tolist()

    # ChromaDB has a 41665-item add limit; batch if needed.
    batch_size = 5000
    for index in range(0, len(raw_texts), batch_size):
        collection.add(
            documents=raw_texts[index:index + batch_size],
            embeddings=embeddings[index:index + batch_size],
            metadatas=metadatas[index:index + batch_size],
            ids=ids[index:index + batch_size],
        )

    print(f"[Vector Store] Stored {collection.count()} chunks in {CHROMA_PATH}/")
    return (collection, embedding_report) if return_report else collection


# ---------------------------------------------------------------------------
# Stage 4: Retrieval
# ---------------------------------------------------------------------------

_embed_model = None

def _get_embed_model() -> SentenceTransformer:
    global _embed_model
    if _embed_model is None:
        _embed_model = SentenceTransformer(EMBEDDING_MODEL)
    return _embed_model


def retrieve(query: str, collection: chromadb.Collection) -> list[dict]:
    model = _get_embed_model()
    query_embedding = model.encode([query]).tolist()
    query_args = {"query_embeddings": query_embedding, "n_results": TOP_K}
    course = normalize_course_code(query)
    if course:
        query_args["where"] = {"course": course}
    results = collection.query(**query_args)
    hits = []
    for text, meta in zip(results["documents"][0], results["metadatas"][0]):
        hits.append({"text": text, "source": meta["source_file"], "metadata": meta})
    return hits


# ---------------------------------------------------------------------------
# Stage 5: Generation
# ---------------------------------------------------------------------------

def generate(query: str, hits: list[dict]) -> str:
    context_parts = []
    for i, hit in enumerate(hits, 1):
        context_parts.append(f"[{i}] Source: {hit['source']}\n{hit['text']}")
    context = "\n\n".join(context_parts)

    user_message = f"Retrieved excerpts:\n\n{context}\n\nQuestion: {query}"

    client = Groq(api_key=os.environ["GROQ_API_KEY"])
    response = client.chat.completions.create(
        model=GROQ_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
        temperature=0.2,
    )
    return response.choices[0].message.content


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    docs = load_documents()
    chunks = chunk_documents(docs)
    collection = build_vector_store(chunks)

    print("\nUnofficial Guide ready. Type 'quit' to exit.\n")
    while True:
        query = input("Ask a question: ").strip()
        if not query:
            continue
        if query.lower() in {"quit", "exit", "q"}:
            break
        hits = retrieve(query, collection)
        answer = generate(query, hits)
        print(f"\n{answer}\n")
