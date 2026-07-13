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

def _read_text(path: str) -> str:
    with open(path, encoding="utf-8", errors="ignore") as f:
        return f.read()


def _load_discord(docs_root: str) -> list[dict]:
    docs = []
    for path in sorted(glob.glob(os.path.join(docs_root, "discord/*.md"))):
        text = _read_text(path)
        match = re.search(r"\[COURSE: (.+?)\] \[SOURCE: (.+?)\] \[DATE: (.+?)\]", text)
        metadata = {"course": match.group(1), "source": match.group(2), "date": match.group(3)} if match else {}
        docs.append({"text": text, "source": Path(path).name, "metadata": metadata})
    print(f"[Ingestion] discord: {len(docs)} files")
    return docs


def _load_rmp(docs_root: str) -> list[dict]:
    docs = []
    for path in sorted(glob.glob(os.path.join(docs_root, "rmp/*.md"))):
        if Path(path).name == "README.md":
            continue
        text = _read_text(path)
        match = re.search(
            r"\[SOURCE: (.+?)\] \[PROFESSOR: (.+?)\] \[SCHOOL: (.+?)\] \[OVERALL: (.+?)\]", text
        )
        metadata = (
            {"source": match.group(1), "professor": match.group(2), "school": match.group(3), "overall": match.group(4)}
            if match
            else {}
        )
        docs.append({"text": text, "source": Path(path).name, "metadata": metadata})
    print(f"[Ingestion] rmp: {len(docs)} files")
    return docs


def _load_catalog(docs_root: str) -> list[dict]:
    docs = []
    for path in sorted(glob.glob(os.path.join(docs_root, "catalog/*.md"))):
        if Path(path).name == "manifest.md":
            continue
        text = _read_text(path)
        metadata = {}
        for field in ("COURSE", "SOURCE", "URL"):
            match = re.search(rf"^{field}: (.+)$", text, re.MULTILINE)
            if match:
                metadata[field.lower()] = match.group(1).strip()
        docs.append({"text": text, "source": Path(path).name, "metadata": metadata})
    print(f"[Ingestion] catalog: {len(docs)} files")
    return docs


def _extract_pdf_text(path: str) -> str:
    with pdfplumber.open(path) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def _extract_docx_text(path: str) -> str:
    document = docx.Document(path)
    return "\n".join(p.text for p in document.paragraphs if p.text.strip())


def _load_syllabi(docs_root: str) -> list[dict]:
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

        course_match = re.search(r"csc(\d+)", Path(path).name, re.IGNORECASE)
        course = f"CSC {course_match.group(1)}" if course_match else None
        metadata = {"course": course, "source": "Syllabus"}
        docs.append({"text": text, "source": Path(path).name, "metadata": metadata})
    print(f"[Ingestion] syllabi: {len(docs)} files")
    return docs


def load_documents(docs_root: str = "documents") -> list[dict]:
    documents = []
    documents += _load_discord(docs_root)
    documents += _load_rmp(docs_root)
    documents += _load_catalog(docs_root)
    documents += _load_syllabi(docs_root)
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
