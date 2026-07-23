import os
import re
import glob
from pathlib import Path

import pdfplumber
import docx
import chromadb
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

def _chunk_text(text: str, chunk_size: int, overlap: int) -> list[str]:
    chunks = []
    start = 0
    while start < len(text):
        end = start + chunk_size
        chunks.append(text[start:end].strip())
        start += chunk_size - overlap
    return [c for c in chunks if c]


def chunk_documents(documents: list[dict]) -> list[dict]:
    chunks = []
    for doc in documents:
        text = doc["text"]
        source = doc["source"]

        if source.endswith(".md"):
            # Split Discord exports on thread-separator lines
            blocks = [b.strip() for b in text.split("\n---\n") if b.strip()]
        else:
            # Split syllabi on section headings
            import re
            blocks = [b.strip() for b in re.split(r"\n(?=##)", text) if b.strip()]

        for block in blocks:
            if len(block) <= CHUNK_SIZE:
                chunks.append({"text": block, "source": source})
            else:
                # Block is too large — apply sliding window
                for sub in _chunk_text(block, CHUNK_SIZE, CHUNK_OVERLAP):
                    chunks.append({"text": sub, "source": source})

    for i, chunk in enumerate(chunks):
        chunk["chunk_id"] = f"{chunk['source']}_{i}"

    print(f"[Chunking] Produced {len(chunks)} chunks")
    return chunks


# ---------------------------------------------------------------------------
# Stage 3: Embedding + Vector Store
# ---------------------------------------------------------------------------

def build_vector_store(chunks: list[dict]) -> chromadb.Collection:
    client = chromadb.PersistentClient(path=CHROMA_PATH)
    collection = client.get_or_create_collection(COLLECTION_NAME)

    if collection.count() > 0:
        print(f"[Vector Store] Collection already has {collection.count()} chunks — skipping re-embed")
        return collection

    model = SentenceTransformer(EMBEDDING_MODEL)
    texts = [c["text"] for c in chunks]
    ids = [c["chunk_id"] for c in chunks]
    metadatas = [{"source": c["source"]} for c in chunks]

    print(f"[Embedding] Encoding {len(texts)} chunks with {EMBEDDING_MODEL}…")
    embeddings = model.encode(texts, show_progress_bar=True, batch_size=64).tolist()

    # ChromaDB has a 41665-item add limit; batch if needed
    batch_size = 5000
    for i in range(0, len(texts), batch_size):
        collection.add(
            documents=texts[i:i+batch_size],
            embeddings=embeddings[i:i+batch_size],
            metadatas=metadatas[i:i+batch_size],
            ids=ids[i:i+batch_size],
        )

    print(f"[Vector Store] Stored {collection.count()} chunks in {CHROMA_PATH}/")
    return collection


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
    results = collection.query(query_embeddings=query_embedding, n_results=TOP_K)
    hits = []
    for text, meta in zip(results["documents"][0], results["metadatas"][0]):
        hits.append({"text": text, "source": meta["source"]})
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
