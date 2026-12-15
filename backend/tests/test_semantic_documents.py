from sqlalchemy.orm import Session

from app.retrieval import structured
from app.semantic.documents import build_all, build_document


def test_document_describes_pokemon_in_search_words(session: Session) -> None:
    detail = structured.get_pokemon(session, "raichu")
    assert detail is not None
    doc = build_document(detail)
    assert doc.startswith("Raichu")
    assert "Electric type" in doc
    assert "very fast (110 speed)" in doc
    assert "Weak to ground" in doc
    assert "lives in forest habitats" in doc
    assert "evolves from pikachu" in doc


def test_documents_are_deterministic_and_cover_everyone(session: Session) -> None:
    first = build_all(session)
    assert first == build_all(session)
    assert [pid for pid, _ in first] == [1, 2, 3, 25, 26, 50]
    assert all(text for _, text in first)
