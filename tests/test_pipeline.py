from app.ingestion.pipeline import ingest_text
from app.ingestion.store import Chunk, to_vector_literal


class FakeEmbedder:
    def embed(self, texts):
        return [[float(len(t)), 0.0] for t in texts]


class FakeStore:
    def __init__(self):
        self.chunks: list[Chunk] = []

    def add(self, chunks):
        self.chunks.extend(chunks)
        return len(chunks)


def test_ingesta_vectoriza_y_guarda_con_metadatos():
    store = FakeStore()
    text = "uno " * 30 + "\n\n" + "dos " * 30

    inserted = ingest_text(
        text,
        "faq",
        FakeEmbedder(),
        store,
        metadata={"file": "a.txt"},
        chunk_size=150,
        chunk_overlap=0,
    )

    assert inserted == len(store.chunks) >= 2
    assert {c.source_type for c in store.chunks} == {"faq"}
    assert store.chunks[0].metadata == {"file": "a.txt"}
    assert store.chunks[0].embedding == [float(len(store.chunks[0].content)), 0.0]


def test_texto_vacio_no_llama_al_embedder_ni_al_store():
    class Boom:
        def embed(self, texts):
            raise AssertionError("no debería llamarse")

    assert ingest_text("   ", "faq", Boom(), FakeStore()) == 0


def test_el_hash_depende_solo_del_contenido():
    a = Chunk("hola", [0.1], "faq")
    b = Chunk("hola", [0.9], "faq", {"x": 1})

    assert a.content_hash == b.content_hash


def test_literal_vectorial_formato_pgvector():
    assert to_vector_literal([0.5, 1, -2.25]) == "[0.5,1.0,-2.25]"
