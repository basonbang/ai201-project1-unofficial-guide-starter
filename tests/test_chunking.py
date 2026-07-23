import pipeline
from pipeline import (
    _fixed_windows,
    _new_chunk_report,
    _split_separator_blocks,
    chunk_documents,
    validate_chunks,
)


def _metadata(source_type, course="CSC 648", **extra):
    return {"source_type": source_type, "course": course, **extra}


def _doc(source, source_type, text, course="CSC 648", **extra):
    return {"source": source, "text": text, "metadata": _metadata(source_type, course, **extra)}


def test_separator_split_only_matches_standalone_separator_lines():
    blocks = _split_separator_blocks("first---inline\n---\nsecond\n  ---  \nthird")

    assert blocks == ["first---inline", "second", "third"]


def test_discord_header_is_removed_and_thread_tags_control_course_metadata():
    document = _doc(
        "class-reviews.md",
        "discord",
        "## [COURSE: Multiple] [SOURCE: Discord] [DATE: 2024]\n\n---\n"
        "**Thread** one - Course(s): CSC 648\nAdvice\n---\n"
        "**Thread** two - Course(s): CSC 600, CSC 648\nComparison\n---\n"
        "**Thread** three - Course(s): general\nOff-topic",
        course="Multiple",
    )

    chunks, report = chunk_documents([document], return_report=True)

    assert [chunk["metadata"]["course"] for chunk in chunks] == ["CSC 648", None]
    assert chunks[1]["metadata"]["course_mentions"] == ["CSC 600", "CSC 648"]
    assert all(not chunk["text"].startswith("## [") for chunk in chunks)
    assert report["skipped_threads"][0]["reason"] == "general/non-CS course tag"


def test_malformed_cross_course_discord_tag_is_retained_with_warning():
    document = _doc(
        "class-reviews.md",
        "discord",
        "## [COURSE: Multiple] [SOURCE: Discord]\n\n---\n"
        "**Thread** one - Course(s): CSC unknown\nAdvice",
        course="Multiple",
    )

    chunks, report = chunk_documents([document], return_report=True)

    assert chunks[0]["metadata"]["course"] is None
    assert any("malformed Course(s) tag" in warning for warning in report["warnings"])


def test_rmp_review_chunks_override_course_and_date_and_keep_invalid_course():
    document = _doc(
        "professor.md",
        "rmp",
        "## [COURSE: Multiple] [SOURCE: RateMyProfessor]\n\n---\n"
        "**Review** [Jan 1st, 2025] - Course: CSC-648 | Quality: 5/5\n> Great\n---\n"
        "**Review** [Feb 2nd, 2025] - Course: 13327 | Quality: 4/5\n> Still useful",
        course="Multiple",
        professor="Ada",
    )

    chunks, _ = chunk_documents([document], return_report=True)

    assert [chunk["metadata"]["course"] for chunk in chunks] == ["CSC 648", None]
    assert [chunk["metadata"]["date"] for chunk in chunks] == ["Jan 1st, 2025", "Feb 2nd, 2025"]
    assert all(chunk["text"].startswith("**Review**") for chunk in chunks)


def test_catalog_subchunks_repeat_heading_within_size_budget(monkeypatch):
    monkeypatch.setattr(pipeline, "CHUNK_SIZE", 70)
    document = _doc(
        "catalog.md",
        "catalog",
        "# CSC 648: Software Engineering\nCOURSE: CSC 648\n\n## Description\n"
        "first paragraph has enough words to require a split.\n\n"
        "second paragraph also has enough words to require another split.",
    )

    chunks, _ = chunk_documents([document], return_report=True)

    assert len(chunks) > 1
    assert all(chunk["text"].startswith("## Description") for chunk in chunks)
    assert all(len(chunk["text"]) <= pipeline.CHUNK_SIZE for chunk in chunks)


def test_syllabus_fixed_window_prefers_whitespace_and_uses_overlap():
    report = _new_chunk_report()
    text = "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda"

    chunks = _fixed_windows(text, size=20, overlap=5, report=report, source="syllabus.txt")

    assert chunks[0].endswith("gamma")
    assert chunks[1].startswith("gamma")
    assert not report["hard_splits"]


def test_chunk_ids_reset_per_document_and_are_stable():
    documents = [
        _doc("one.md", "discord", "**Thread** one\nAdvice"),
        _doc("two.md", "discord", "**Thread** two\nAdvice"),
    ]

    first, _ = chunk_documents(documents, return_report=True)
    second, _ = chunk_documents(documents, return_report=True)

    assert [chunk["chunk_id"] for chunk in first] == ["one.md::0000", "two.md::0000"]
    assert [chunk["chunk_id"] for chunk in first] == [chunk["chunk_id"] for chunk in second]


def test_validation_separates_errors_from_quality_warnings():
    chunks = [
        {
            "text": "## [COURSE: CSC 648]",
            "source": "discord.md",
            "chunk_id": "discord.md::0000",
            "metadata": _metadata("discord"),
        },
        {
            "text": "short",
            "source": "catalog.md",
            "chunk_id": "catalog.md::0000",
            "metadata": _metadata("catalog"),
        },
    ]

    report = validate_chunks(chunks)

    assert any("raw document metadata" in error for error in report["errors"])
    assert any("catalog chunk does not start" in error for error in report["errors"])
    assert any("tiny chunk" in warning for warning in report["warnings"])
