"""Curadoria do acervo por IA (QA dos 5 canais, 25/11): homônimo, época e lugar errados saem antes do storyboard."""

from __future__ import annotations

from types import SimpleNamespace

from studio.core.project.document import ProjectDoc, Segment
from studio.core.project.pool import Pool, PoolItem
from studio.workers.pipeline import authoring, mock_content, pool_curation


def _doc() -> ProjectDoc:
    seg = Segment(id="seg_a", text={"pt-BR": "Marco Aurélio governou Roma durante a Peste Antonina, em 165."})
    return ProjectDoc(id="prj_cur", title="Como Marco Aurélio atravessou uma PESTE", style_id="historia-documental",
                      topic="Marco Aurélio e a Peste Antonina", segments=[seg])


def _pool() -> Pool:
    return Pool(items=[
        PoolItem(id="p1", tier="free", desc="Velório-Marco-Aurélio-Garcia", credit="PT - Partido dos Trabalhadores",
                 source_id="openverse:1", topic="Marco Aurélio", score=0.5),
        PoolItem(id="p2", tier="free", desc="Equestrian statue of Marcus Aurelius, Capitoline Museums",
                 source_id="commons:File:statue.jpg", topic="Marco Aurélio", score=0.9),
        PoolItem(id="p3", tier="official", desc="Capa oficial", source_id="found:https://x.example/o.jpg"),
        PoolItem(id="p4", tier="stock", desc="vibrant piazza san marco footage in venice", media="clip",
                 source_id="pexels-video:4", topic="Marco", score=0.3),
    ])


def test_rejected_items_leave_the_pool_with_a_warning():
    pool, notes = pool_curation.apply_rejections(
        _pool(), [{"id": "p1", "reason": "homônimo: político brasileiro"}, {"id": "p4", "reason": "lugar errado"},
                  {"id": "p3", "reason": "não pedido"}, {"id": "p99", "reason": "inventado"}],
        allowed={"p1", "p2", "p4"})
    assert [i.id for i in pool.items] == ["p2", "p3"]  # o oficial não foi pedido: fica; id inventado é ignorado
    assert [i.curated for i in pool.items] == [True, False]  # só o que a curadoria viu e aceitou fica marcado
    assert len(notes) == 1 and notes[0].startswith("Curadoria por IA: 2 foto(s)")
    assert "Velório-Marco-Aurélio-Garcia" in notes[0] and "homônimo" in notes[0]


def test_only_keyword_tiers_go_to_the_curator_and_the_prompt_says_what_it_needs():
    items = pool_curation.candidates(_pool())
    assert [i.id for i in items] == ["p2", "p1", "p4"]  # banco e livre, pela nota
    prompt = pool_curation.build_prompt(_doc(), items)
    assert "Marco Aurélio e a Peste Antonina" in prompt and "Peste Antonina, em 165" in prompt
    assert "p1 | image | ? | busca: Marco Aurélio | Velório-Marco-Aurélio-Garcia | crédito: PT" in prompt


def test_curate_drops_what_the_llm_refuses(monkeypatch):
    calls = []

    def fake_llm(task, system, prompt, schema, context, project_id, job_id):
        calls.append(task)
        return SimpleNamespace(data={"reject": [{"id": "p1", "reason": "homônimo"}]}), "claude_code"

    monkeypatch.setattr(authoring, "_llm", fake_llm)
    pool, notes = pool_curation.curate(_doc(), _pool())
    assert calls == ["pool_curation"]
    assert "p1" not in {i.id for i in pool.items} and notes


def test_curate_without_llm_keeps_the_pool_and_warns(monkeypatch):
    def broken(*_args, **_kwargs):
        raise RuntimeError("limite de uso do plano do Claude atingido")

    monkeypatch.setattr(authoring, "_llm", broken)
    pool, notes = pool_curation.curate(_doc(), _pool())
    assert [i.id for i in pool.items] == ["p1", "p2", "p3", "p4"]
    assert notes and "não rodou" in notes[0]


def test_offline_curator_refuses_nothing():
    assert mock_content.mock_pool_curation({"items": 3}) == {"reject": []}
    empty, notes = pool_curation.curate(_doc(), Pool(items=[]))
    assert empty.items == [] and notes == []


def test_search_queries_go_in_english_and_labels_stay(isolated_settings, monkeypatch):
    from studio.workers.pipeline.media_pool import Topic

    topics = [Topic(id="t1", label="Rússia", query="Rússia"), Topic(id="t2", label="Pequim", query="Pequim"),
              Topic(id="t3", label="China", query="China")]
    calls = []

    def fake_llm(task, system, prompt, schema, context, project_id, job_id):
        calls.append(task)
        assert context["labels"] == ["Rússia", "Pequim", "China"]
        return SimpleNamespace(data={"queries": [{"label": "Rússia", "query": "Russia"},
                                                 {"label": "Pequim", "query": "Beijing"},
                                                 {"label": "Inventado", "query": "nope"}]}), "claude_code"

    monkeypatch.setattr(authoring, "_llm", fake_llm)
    out = pool_curation.english_topics(_doc(), topics)
    assert [(t.label, t.query) for t in out] == [("Rússia", "Russia"), ("Pequim", "Beijing"), ("China", "China")]
    assert pool_curation.english_topics(_doc(), topics) == out and calls == ["search_queries"]  # cache: um pedido só


def test_search_queries_keep_the_topics_without_llm_or_in_english(isolated_settings, monkeypatch):
    from studio.workers.pipeline.media_pool import Topic

    topics = [Topic(id="t1", label="França", query="França")]
    monkeypatch.setattr(authoring, "_llm", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("sem Claude")))
    assert pool_curation.english_topics(_doc(), topics) == topics
    english = _doc()
    english.primary_language = "en-US"
    assert pool_curation.english_topics(english, topics) == topics


def test_curated_items_are_marked_even_without_rejections():
    pool, notes = pool_curation.apply_rejections(_pool(), [], allowed={"p1", "p2", "p4"})
    assert notes == [] and {i.id for i in pool.items if i.curated} == {"p1", "p2", "p4"}


def test_curated_stock_photo_fits_the_scene_that_cites_its_topic():
    """QA de 26/11: a descrição do banco vem em inglês e a fala em português; a prova por palavra em comum nunca
    passava e o Short dos fusos saiu só com cartões e IA, com a Torre Eiffel e o Kremlin no acervo."""
    from studio.workers.pipeline.media_pool import fits_scene

    eiffel = PoolItem(id="p9", tier="stock", desc="Stunning view of the Eiffel Tower in Paris at sunset",
                      source_id="pexels:9", topic="Paris", score=0.8)
    fala = "Hoje, quando Paris marca meio-dia, no Taiti é uma da manhã."
    assert not fits_scene(eiffel, fala)  # sem curadoria: a regra antiga (homônimo) continua
    curated = eiffel.model_copy(update={"curated": True})
    assert fits_scene(curated, fala)
    assert not fits_scene(curated, "A China, enorme, escolheu um fuso só.")  # o tópico não está na fala


def test_curator_is_told_to_drop_stock_animations_with_foreign_text():
    """QA de 26/11: o "animation of bank" do Pexels mostrava a placa "DEPOSIT" num vídeo em português."""
    assert "DEPOSIT" in pool_curation.SYSTEM and "não é em inglês" in pool_curation.SYSTEM
