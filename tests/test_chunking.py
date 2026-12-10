import pytest

from app.ingestion.chunking import chunk_text


def test_texto_vacio_no_produce_chunks():
    assert chunk_text("  \n\n ") == []


def test_texto_corto_es_un_solo_chunk():
    assert chunk_text("Hola mundo") == ["Hola mundo"]


def test_ningun_chunk_supera_el_tamano():
    text = "\n\n".join(f"Párrafo número {i} " + "palabra " * 30 for i in range(20))

    chunks = chunk_text(text, size=200, overlap=40)

    assert len(chunks) > 1
    assert all(len(chunk) <= 200 for chunk in chunks)


def test_un_parrafo_enorme_se_parte_por_palabras():
    chunks = chunk_text("palabra " * 100, size=50, overlap=0)

    assert all(len(chunk) <= 50 for chunk in chunks)
    assert " ".join(chunks).split() == ["palabra"] * 100


def test_los_chunks_consecutivos_se_solapan():
    text = "\n\n".join(f"parrafo{i} " + "x" * 60 for i in range(6))

    chunks = chunk_text(text, size=150, overlap=30)

    assert chunks[1].startswith("x" * 30)


def test_overlap_debe_ser_menor_que_size():
    with pytest.raises(ValueError):
        chunk_text("texto", size=10, overlap=10)
