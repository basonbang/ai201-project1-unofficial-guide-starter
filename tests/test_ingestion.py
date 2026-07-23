import pytest

from pipeline import IngestionValidationError, load_documents, normalize_course_code


@pytest.mark.parametrize(
    ("raw_value", "expected"),
    [
        ("CSC648", "CSC 648"),
        ("csc 648", "CSC 648"),
        ("CS210", "CSC 210"),
        ("CSC 300GW", "CSC 300GW"),
        ("notes_csc210_syllabus", "CSC 210"),
        ("CSC 64", None),
        ("CSC 6480", None),
        ("13327", None),
        (None, None),
    ],
)
def test_normalize_course_code(raw_value, expected):
    assert normalize_course_code(raw_value) == expected


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_load_documents_normalizes_all_source_metadata(tmp_path):
    _write(
        tmp_path / "discord" / "csc648.md",
        "## [COURSE: csc648] [SOURCE: Discord] [DATE: Spring 2024]\n\n**Thread**\nUseful advice.",
    )
    _write(
        tmp_path / "rmp" / "professor.md",
        "## [COURSE: Multiple] [SOURCE: RateMyProfessor] [PROFESSOR: Ada] "
        "[SCHOOL: SFSU] [OVERALL: 4/5]\n\n---\n**Review** [Jan 1st, 2025] - Course: CSC 648",
    )
    _write(
        tmp_path / "catalog" / "csc648.md",
        "# CSC 648: Software Engineering\n\nCOURSE: CSC 648\nSOURCE: SFSU Course Catalog\n"
        "URL: https://example.test/csc648\n\n## Description\nSoftware engineering.",
    )
    _write(tmp_path / "syllabi" / "csc210_syllabus.txt", "Syllabus content")

    documents = load_documents(str(tmp_path))
    by_type = {doc["metadata"]["source_type"]: doc for doc in documents}

    assert set(by_type) == {"discord", "rmp", "catalog", "syllabus"}
    assert by_type["discord"]["metadata"]["course"] == "CSC 648"
    assert by_type["rmp"]["metadata"]["course"] == "Multiple"
    assert by_type["rmp"]["metadata"]["professor"] == "Ada"
    assert by_type["catalog"]["metadata"]["title"] == "CSC 648: Software Engineering"
    assert by_type["catalog"]["metadata"]["url"] == "https://example.test/csc648"
    assert by_type["syllabus"]["metadata"]["course"] == "CSC 210"
    assert all(set(doc["metadata"]) == {
        "course", "source_type", "date", "professor", "school", "overall", "url", "title"
    } for doc in documents)


def test_load_documents_aggregates_header_source_and_course_errors(tmp_path):
    _write(
        tmp_path / "discord" / "bad_source.md",
        "## [COURSE: invalid] [SOURCE: RateMyProfessor] [DATE: Spring 2024]",
    )
    _write(tmp_path / "syllabi" / "no_course.txt", "Syllabus content")

    with pytest.raises(IngestionValidationError) as exc_info:
        load_documents(str(tmp_path))

    message = str(exc_info.value)
    assert "bad_source.md: missing or invalid course metadata" in message
    assert "bad_source.md: header source 'RateMyProfessor' does not match directory source type 'discord'" in message
    assert "no_course.txt: missing or invalid course metadata" in message


def test_directory_source_type_is_not_overridden_by_header(tmp_path):
    _write(
        tmp_path / "rmp" / "review.md",
        "## [COURSE: Multiple] [SOURCE: Catalog] [PROFESSOR: Ada] [SCHOOL: SFSU] [OVERALL: 4/5]",
    )

    with pytest.raises(IngestionValidationError) as exc_info:
        load_documents(str(tmp_path))

    assert "directory source type 'rmp'" in str(exc_info.value)


def test_cross_course_discord_document_keeps_multiple_course_value(tmp_path):
    _write(
        tmp_path / "discord" / "class_reviews.md",
        "## [COURSE: Multiple] [SOURCE: Discord] [DATE: 2024]\n\n**Thread**\nCourse discussion.",
    )

    documents = load_documents(str(tmp_path))

    assert documents[0]["metadata"]["course"] == "Multiple"
