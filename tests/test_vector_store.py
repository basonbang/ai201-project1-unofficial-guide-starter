import pipeline
from pipeline import (
    ChunkValidationError,
    _chroma_metadata,
    _embedding_text,
    _runtime_max_sequence_length,
    _truncated_embedding_ids,
    build_vector_store,
    retrieve,
)


class Encoded(list):
    def tolist(self):
        return list(self)


class FakeTokenizer:
    model_max_length = 6

    def __call__(self, text, add_special_tokens=True, truncation=False):
        return {"input_ids": text.split()}


class FakeModel:
    max_seq_length = 4
    tokenizer = FakeTokenizer()

    def __init__(self):
        self.encoded_texts = None

    def encode(self, texts, **_kwargs):
        self.encoded_texts = texts
        return Encoded([[float(index)] for index, _ in enumerate(texts)])


class FakeCollection:
    def __init__(self):
        self.add_calls = []
        self.query_args = None

    def add(self, **kwargs):
        self.add_calls.append(kwargs)

    def count(self):
        return sum(len(call["ids"]) for call in self.add_calls)

    def query(self, **kwargs):
        self.query_args = kwargs
        return {
            "documents": [["retrieved raw text"]],
            "metadatas": [[{"source_file": "source.md", "source_type": "discord"}]],
        }


class FakeClient:
    def __init__(self):
        self.deleted = []
        self.collection = FakeCollection()

    def delete_collection(self, name):
        self.deleted.append(name)

    def create_collection(self, _name):
        return self.collection


class MissingCollectionClient(FakeClient):
    def delete_collection(self, _name):
        raise pipeline.NotFoundError("missing")


def _chunk(source_type="discord", course="CSC 648", text="**Thread**\nUseful advice"):
    return {
        "source": "source.md",
        "chunk_id": "source.md::0000",
        "text": text,
        "metadata": {
            "source_type": source_type,
            "course": course,
            "professor": "Ada",
            "date": None,
            "course_mentions": ["CSC 648", "CSC 600"],
            "chunk_index": 0,
        },
    }


def test_embedding_prefix_is_embed_only_for_discord_and_rmp():
    discord = _chunk()
    catalog = _chunk(source_type="catalog", text="## Description\nUseful advice")

    assert _embedding_text(discord).startswith("Professor: Ada | Course: CSC 648 | Source: discord")
    assert _embedding_text(discord).endswith(discord["text"])
    assert _embedding_text(catalog) == catalog["text"]


def test_chroma_metadata_flattens_and_omits_unsupported_values():
    metadata = _chroma_metadata(_chunk())

    assert metadata == {
        "source_file": "source.md",
        "source_type": "discord",
        "course": "CSC 648",
        "professor": "Ada",
        "chunk_index": 0,
    }


def test_runtime_limit_and_truncated_ids_are_inspected_from_model():
    model = FakeModel()
    chunks = [_chunk(), _chunk(text="**Thread**\nShort")]
    texts = ["one two three four five", "one two"]

    assert _runtime_max_sequence_length(model) == 4
    assert _truncated_embedding_ids(model, texts, chunks) == ["source.md::0000"]


def test_build_recreates_collection_stores_raw_text_and_embeds_prefixed_text():
    client = FakeClient()
    model = FakeModel()
    chunk = _chunk()

    collection, report = build_vector_store([chunk], client=client, model=model, return_report=True)

    assert client.deleted == [pipeline.COLLECTION_NAME]
    assert collection.add_calls[0]["documents"] == [chunk["text"]]
    assert model.encoded_texts[0].startswith("Professor: Ada | Course: CSC 648 | Source: discord")
    assert collection.add_calls[0]["metadatas"][0]["source_file"] == "source.md"
    assert "course_mentions" not in collection.add_calls[0]["metadatas"][0]
    assert report == {"runtime_max_sequence_length": 4, "truncated_chunk_ids": ["source.md::0000"]}


def test_build_creates_collection_when_no_previous_collection_exists():
    collection = build_vector_store([_chunk()], client=MissingCollectionClient(), model=FakeModel())

    assert collection.count() == 1


def test_build_blocks_invalid_chunk_before_recreating_collection():
    client = FakeClient()
    invalid = _chunk()
    invalid["metadata"]["source_type"] = "unknown"

    try:
        build_vector_store([invalid], client=client, model=FakeModel())
    except ChunkValidationError:
        pass
    else:
        raise AssertionError("expected invalid chunks to block the vector store")

    assert client.deleted == []


def test_retrieve_filters_only_explicit_course_queries(monkeypatch):
    model = FakeModel()
    monkeypatch.setattr(pipeline, "_embed_model", model)
    collection = FakeCollection()

    hits = retrieve("How hard is cs648?", collection)

    assert collection.query_args["where"] == {"course": "CSC 648"}
    assert hits == [{"text": "retrieved raw text", "source": "source.md", "metadata": {"source_file": "source.md", "source_type": "discord"}}]

    retrieve("Which elective has the heaviest workload?", collection)

    assert "where" not in collection.query_args
