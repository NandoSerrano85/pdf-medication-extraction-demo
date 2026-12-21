"""Questions about a packet: the lookup, the checks on the answer, the route."""

import json

import httpx
import pytest

from medextract import assistant
from medextract.auth import read_access_log
from test_api_and_llm import _client


@pytest.fixture
def okonkwo(sample_extractions):
    by_id, _destination = sample_extractions
    return by_id["case-okonkwo-dm"]


class _Reply:
    status_code = 200

    def __init__(self, content: str):
        self._content = content

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {
            "model": "served-name",
            "choices": [{"message": {"content": self._content}}],
            "usage": {"prompt_tokens": 400, "completion_tokens": 20},
        }


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch):
    """Tests never wait for a service to wake unless they say so."""

    monkeypatch.setattr(assistant, "WAKE_SECONDS", 0.0)
    monkeypatch.setattr(assistant, "EMBED_WAKE_SECONDS", 0.0)
    monkeypatch.setattr(assistant, "_WAKE_PAUSE", 0.0)


@pytest.fixture(autouse=True)
def _no_library(monkeypatch, tmp_path):
    """These tests are about the packet. The published sources have their
    own in test_library.py."""

    empty = tmp_path / "no-library"
    empty.mkdir()
    monkeypatch.setenv("MEDEXTRACT_LIBRARY_DIR", str(empty))


def _model(monkeypatch, content: str) -> list[dict]:
    """Stand in for the model service. Returns what was sent to it."""

    sent: list[dict] = []

    def post(url, *, json, headers, timeout):
        sent.append({"url": url, "body": json, "headers": headers})
        return _Reply(content)

    monkeypatch.setenv(assistant.URL_ENV, "http://model.test:8080/v1/")
    monkeypatch.setenv(assistant.MODEL_ENV, "qwen3.5-2b")
    monkeypatch.delenv(assistant.EMBED_URL_ENV, raising=False)
    monkeypatch.setattr(assistant.httpx, "post", post)
    return sent


def test_off_unless_a_model_service_is_named(monkeypatch, okonkwo):
    monkeypatch.delenv(assistant.URL_ENV, raising=False)
    assert assistant.status() == {
        "enabled": False,
        "model": None,
        "lookup_by_meaning": False,
        "published": None,
    }
    with pytest.raises(assistant.AssistantOff):
        assistant.ask(okonkwo, "What dose of metformin?")


def test_passages_keep_their_page_and_drop_the_repeated_banner(okonkwo):
    found = assistant.passages(okonkwo)
    pages = {item.page for item in found if item.kind == "page"}
    assert pages == {1, 2, 3, 4}
    assert not any("NOT A REAL PATIENT" in item.text for item in found)
    # The patient heading every page repeats is kept once.
    assert sum("Patient: Samira Okonkwo" in item.text for item in found) == 1
    rows = [item for item in found if item.kind == "list"]
    assert len(rows) == len(okonkwo.medications)
    assert all(item.medication_id for item in rows)
    assert sum(item.kind == "whole_list" for item in found) == 1


def test_lookup_finds_the_page_that_answers(okonkwo):
    ranked = assistant.retrieve("Why is metformin on hold?", assistant.passages(okonkwo))
    assert ranked[0][0].page == 4
    assert "HOLD metformin" in ranked[0][0].text
    assert len(ranked) <= assistant.TOP_PASSAGES


def test_a_brand_name_looks_up_its_generic(okonkwo):
    ranked = assistant.retrieve("What dose of Lipitor?", assistant.passages(okonkwo))
    assert any("torvastatin" in item.text for item, _score in ranked)


def test_a_question_about_all_medications_gets_the_whole_list(okonkwo):
    ranked = assistant.retrieve("Which medicines is she taking?", assistant.passages(okonkwo))
    assert ranked[0][0].kind == "whole_list"
    for medication in okonkwo.medications:
        assert medication.medication_name.raw in ranked[0][0].text


def test_only_the_looked_up_passages_go_to_the_model(monkeypatch, okonkwo):
    sent = _model(monkeypatch, "It is held this week if she is vomiting [1].")
    result = assistant.ask(okonkwo, "Why is metformin on hold?")
    assert sent[0]["url"] == "http://model.test:8080/v1/chat/completions"
    prompt = sent[0]["body"]["messages"][1]["content"]
    assert "[1] (page 4)" in prompt and "HOLD metformin" in prompt
    # The A1c line on page 1 shares no word with the question.
    assert "A1c" not in prompt
    assert sent[0]["body"]["temperature"] == 0
    assert result["found"] and result["asked_model"]
    assert result["model"] == "qwen3.5-2b"
    assert [source["used"] for source in result["sources"]][0] is True
    assert result["sources"][0]["page"] == 4
    assert "HOLD metformin" in result["sources"][0]["line"]
    assert result["notes"] == []
    assert result["tokens"] == {"question": 400, "answer": 20}


def test_the_model_is_not_asked_when_nothing_matches(monkeypatch, okonkwo):
    sent = _model(monkeypatch, "should never be used")
    result = assistant.ask(okonkwo, "zebra giraffe?")
    assert sent == []
    assert result["answer"] == assistant.NOT_FOUND
    assert not result["found"] and not result["asked_model"]
    assert result["sources"] == []


def test_a_number_on_no_passage_is_called_out(monkeypatch, okonkwo):
    _model(monkeypatch, "The dose is 75 units at bedtime [1].")
    result = assistant.ask(okonkwo, "What dose of insulin glargine?")
    assert any("75" in note for note in result["notes"])


def test_a_passage_number_that_was_not_sent_is_dropped(monkeypatch, okonkwo):
    _model(monkeypatch, "<think>hm</think>It is 18 units at bedtime [9].")
    result = assistant.ask(okonkwo, "What dose of insulin glargine?")
    assert "[9]" not in result["answer"] and "think" not in result["answer"]
    assert not any(source["used"] for source in result["sources"])
    assert any("did not say which passage" in note for note in result["notes"])


def test_not_found_with_extra_words_is_still_not_found(monkeypatch, okonkwo):
    _model(monkeypatch, "The passages do not mention warfarin. Not found in this packet.")
    result = assistant.ask(okonkwo, "What is the dose of warfarin?")
    assert result["answer"] == assistant.NOT_FOUND
    assert not result["found"] and result["notes"] == []


def test_a_model_service_that_fails_is_reported(monkeypatch, okonkwo):
    _model(monkeypatch, "unused")

    def post(*args, **kwargs):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(assistant.httpx, "post", post)
    with pytest.raises(assistant.AssistantFailed):
        assistant.ask(okonkwo, "What dose of insulin glargine?")
    # The next question is not turned away as busy.
    assert assistant._ONE_AT_A_TIME.acquire(blocking=False)
    assistant._ONE_AT_A_TIME.release()


def test_one_question_at_a_time(monkeypatch, okonkwo):
    _model(monkeypatch, "unused")
    assert assistant._ONE_AT_A_TIME.acquire(blocking=False)
    try:
        with pytest.raises(assistant.AssistantBusy):
            assistant.ask(okonkwo, "What dose of insulin glargine?")
    finally:
        assistant._ONE_AT_A_TIME.release()


def test_ask_route_is_hidden_when_off(tmp_path, monkeypatch):
    monkeypatch.delenv(assistant.URL_ENV, raising=False)
    client = _client(tmp_path)
    assert client.get("/api/cases/mini-case").json()["assistant"] == {
        "enabled": False,
        "model": None,
        "lookup_by_meaning": False,
        "published": None,
    }
    assert client.get("/api/health").json()["assistant"] is False
    asked = client.post("/api/cases/mini-case/ask", json={"question": "What dose?"})
    assert asked.status_code == 404


def test_ask_route_answers_and_logs_without_the_question(tmp_path, monkeypatch):
    _model(monkeypatch, "Lisinopril 10 mg [1].")
    client = _client(tmp_path)
    assert client.get("/api/cases/mini-case").json()["assistant"] == {
        "enabled": True,
        "model": "qwen3.5-2b",
        "lookup_by_meaning": False,
        "published": {"documents": 0, "labels": 0, "papers": 0, "drugs": 0},
    }
    asked = client.post(
        "/api/cases/mini-case/ask", json={"question": "What dose of lisinopril is written?"}
    )
    assert asked.status_code == 200
    body = asked.json()
    assert body["answer"] == "Lisinopril 10 mg [1]."
    assert body["sources"][0]["used"]
    entries = read_access_log(tmp_path / "review", limit=20)
    asks = [entry for entry in entries if entry["action"] == "ask"]
    assert len(asks) == 1 and asks[0]["case_id"] == "mini-case"
    assert "lisinopril" not in json.dumps(asks).lower()


def test_ask_route_needs_a_sign_in_and_a_real_question(tmp_path, monkeypatch):
    _model(monkeypatch, "unused")
    signed_out = _client(tmp_path, user=None)
    assert (
        signed_out.post("/api/cases/mini-case/ask", json={"question": "dose?"}).status_code == 401
    )
    client = _client(tmp_path)
    assert client.post("/api/cases/mini-case/ask", json={"question": ""}).status_code == 422
    assert client.post("/api/cases/mini-case/ask", json={"question": "x" * 301}).status_code == 422


def test_a_failing_model_service_is_a_plain_message(tmp_path, monkeypatch):
    _model(monkeypatch, "unused")

    def post(*args, **kwargs):
        raise httpx.ReadTimeout("slow")

    monkeypatch.setattr(assistant.httpx, "post", post)
    client = _client(tmp_path)
    asked = client.post("/api/cases/mini-case/ask", json={"question": "What dose of lisinopril?"})
    assert asked.status_code == 502
    assert asked.json()["detail"] == "The model took too long to answer."


# --- lookup by meaning --------------------------------------------------------

# A stand-in embedding model: each text becomes counts of a few ideas. "Blood
# thinner" and "warfarin" share an idea and no word.
_IDEAS = {
    "thinner": 0, "anticoagulant": 0, "warfarin": 0, "apixaban": 0, "clot": 0,
    "statin": 1, "cholesterol": 1, "atorvastatin": 1,
    "insulin": 2, "glargine": 2,
    "metformin": 3,
    "zebra": 4,
}  # fmt: skip


def _meaning(monkeypatch, *, fail: bool = False) -> list[list[str]]:
    """Stand in for the embedding service. Returns the batches sent to it."""

    sent: list[list[str]] = []

    def embed(texts):
        if fail:
            raise assistant.AssistantFailed("The embedding service did not answer.")
        sent.append(list(texts))
        out = []
        for text in texts:
            vector = [0.0] * 5
            for word, idea in _IDEAS.items():
                vector[idea] += text.lower().count(word)
            length = sum(value * value for value in vector) ** 0.5 or 1.0
            out.append([value / length for value in vector])
        return out

    monkeypatch.setenv(assistant.EMBED_URL_ENV, "http://embed.test:8080/v1")
    monkeypatch.setattr(assistant, "_embed", embed)
    assistant._kept.clear()
    return sent


def test_a_reworded_question_misses_by_words_and_is_found_by_meaning(
    monkeypatch, sample_extractions
):
    singh = sample_extractions[0]["case-singh-scan"]
    found = assistant.passages(singh)
    by_words = assistant.retrieve("Is something there for a clot?", found)
    assert not any(
        "warfarin" in item.text.lower() and item.kind == "page" for item, _score in by_words
    )
    _meaning(monkeypatch)
    combined = assistant.retrieve_combined("Is something there for a clot?", found)
    assert "warfarin" in combined[0][0].text.lower()
    assert len(combined) <= assistant.TOP_PASSAGES


def test_an_exact_name_still_comes_first_when_combined(monkeypatch, okonkwo):
    _meaning(monkeypatch)
    combined = assistant.retrieve_combined("Why is metformin on hold?", assistant.passages(okonkwo))
    assert "HOLD metformin" in combined[0][0].text


def test_the_whole_list_keeps_its_place_when_combined(monkeypatch, okonkwo):
    _meaning(monkeypatch)
    combined = assistant.retrieve_combined(
        "Which medicines is she taking?", assistant.passages(okonkwo)
    )
    assert combined[0][0].kind == "whole_list"
    assert sum(item.kind == "whole_list" for item, _score in combined) == 1


def test_passages_are_embedded_once_for_a_packet(monkeypatch, okonkwo):
    sent = _meaning(monkeypatch)
    found = assistant.passages(okonkwo)
    assistant.retrieve_combined("Which statin?", found)
    assistant.retrieve_combined("How much insulin?", found)
    # The passages once, then one question each time.
    assert [len(batch) for batch in sent] == [len(found), 1, 1]


def test_a_long_passage_is_cut_before_it_is_embedded(monkeypatch):
    # The service refuses more than 512 word pieces, and one refusal turned
    # the lookup by meaning off for the whole packet.
    sent = _meaning(monkeypatch)
    long_page = "\n".join(f"1982-06-{day:02d}T01:50:53-04:00" for day in range(1, 29))
    found = [assistant.Passage(page=1, text=long_page), assistant.Passage(page=1, text="warfarin")]
    assistant.retrieve_by_meaning("blood thinner?", found)
    assert len(long_page) > assistant.EMBED_CHARS
    assert max(len(text) for text in sent[0]) <= assistant.EMBED_CHARS


def test_nothing_close_in_words_or_meaning_does_not_ask_the_model(monkeypatch, okonkwo):
    asked = _model(monkeypatch, "should never be used")
    _meaning(monkeypatch)
    result = assistant.ask(okonkwo, "zebra?")
    assert asked == []
    assert result["answer"] == assistant.NOT_FOUND
    assert result["lookup"] == "words and meaning"
    assert result["notes"] == ["No part of this packet matches the question."]


def test_the_line_shown_is_picked_by_meaning_when_no_word_matches(monkeypatch, sample_extractions):
    singh = sample_extractions[0]["case-singh-scan"]
    _model(monkeypatch, "Warfarin 5 mg [1].")
    _meaning(monkeypatch)
    result = assistant.ask(singh, "Is there an anticoagulant?")
    assert result["lookup"] == "words and meaning"
    first = result["sources"][0]
    assert first["kind"] == "page" and "warfarin" in first["line"].lower()


def test_words_alone_when_the_embedding_service_is_down(monkeypatch, okonkwo):
    _model(monkeypatch, "It is held this week if she is vomiting [1].")
    _meaning(monkeypatch, fail=True)
    result = assistant.ask(okonkwo, "Why is metformin on hold?")
    assert result["lookup"] == "words"
    assert result["sources"][0]["page"] == 4
    assert any("matched by their words only" in note for note in result["notes"])


def test_embedding_service_request_and_reply(monkeypatch):
    seen = {}

    class Reply:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {
                "data": [
                    {"index": 1, "embedding": [0.0, 2.0]},
                    {"index": 0, "embedding": [3.0, 4.0]},
                ]
            }

    def post(url, *, json, headers, timeout):
        seen.update(url=url, body=json)
        return Reply()

    monkeypatch.setenv(assistant.EMBED_URL_ENV, "http://embed.test:8080/v1/")
    monkeypatch.setenv(assistant.EMBED_MODEL_ENV, "bge-small-en-v1.5")
    monkeypatch.setattr(assistant.httpx, "post", post)
    vectors = assistant._embed(["one", "two"])
    assert seen["url"] == "http://embed.test:8080/v1/embeddings"
    assert seen["body"] == {"model": "bge-small-en-v1.5", "input": ["one", "two"]}
    # Put back in the order asked, each scaled to length one.
    assert vectors == [[0.6, 0.8], [0.0, 1.0]]


def test_the_word_lookup_keeps_finding_the_right_page_on_the_sample_packets(sample_extractions):
    """A floor under the lookup, so a change that makes it worse fails here.
    For every medication the reader found: is a page passage that names it
    among the passages sent for "What is the dose of X?". Measured
    2026-12-19: 63 of 66. No model is needed for this."""

    by_id, _destination = sample_extractions
    asked = found = 0
    for extraction in by_id.values():
        passages = assistant.passages(extraction)
        for medication in extraction.medications:
            name = medication.medication_name.raw
            if not name or not medication.dose.raw:
                continue
            asked += 1
            chosen = assistant.retrieve(f"What is the dose of {name}?", passages)
            found += any(
                item.kind == "page" and name.lower() in item.text.lower() for item, _score in chosen
            )
    assert asked >= 50
    assert found / asked >= 0.9, f"{found} of {asked}"


def test_a_sleeping_model_service_is_waited_for(monkeypatch, okonkwo):
    """The first connection to a sleeping service is refused and the model
    then answers "not ready" while it loads. Both are tried again."""

    _model(monkeypatch, "unused")
    monkeypatch.setattr(assistant, "WAKE_SECONDS", 30.0)
    tries = []

    class Loading:
        status_code = 503

    def post(url, *, json, headers, timeout):
        tries.append(url)
        if len(tries) == 1:
            raise httpx.ConnectError("refused")
        if len(tries) == 2:
            return Loading()
        return _Reply("It is held this week if she is vomiting [1].")

    monkeypatch.setattr(assistant.httpx, "post", post)
    result = assistant.ask(okonkwo, "Why is metformin on hold?")
    assert len(tries) == 3
    assert result["found"] and result["sources"][0]["used"]


def test_a_service_that_stays_down_stops_being_waited_for(monkeypatch, okonkwo):
    _model(monkeypatch, "unused")
    tries = []

    def post(*args, **kwargs):
        tries.append(1)
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(assistant.httpx, "post", post)
    with pytest.raises(assistant.AssistantFailed):
        assistant.ask(okonkwo, "Why is metformin on hold?")
    assert len(tries) == 1


def test_a_reply_that_is_an_error_is_not_tried_again(monkeypatch, okonkwo):
    _model(monkeypatch, "unused")
    monkeypatch.setattr(assistant, "WAKE_SECONDS", 30.0)
    tries = []

    class Broken:
        status_code = 500

        def raise_for_status(self):
            raise httpx.HTTPStatusError("500", request=None, response=None)

    def post(*args, **kwargs):
        tries.append(1)
        return Broken()

    monkeypatch.setattr(assistant.httpx, "post", post)
    with pytest.raises(assistant.AssistantFailed):
        assistant.ask(okonkwo, "Why is metformin on hold?")
    assert len(tries) == 1


# --- drug class names ---------------------------------------------------------


def test_a_class_name_also_looks_for_its_drugs(sample_extractions):
    singh = sample_extractions[0]["case-singh-scan"]
    found = assistant.passages(singh)
    for question in ("Which beta blocker and dose?", "Is she on any beta-blockers?"):
        top = assistant.retrieve(question, found)
        assert any(
            "metoprolol" in item.text.lower() and item.kind == "page" for item, _score in top
        ), question


def test_the_model_is_told_which_drug_on_the_passages_is_in_the_class(sample_extractions):
    singh = sample_extractions[0]["case-singh-scan"]
    question = "Which beta blocker and dose?"
    chosen = [item for item, _score in assistant.retrieve(question, assistant.passages(singh))]
    prompt = assistant.build_prompt(question, chosen)
    assert "Drug class note: metoprolol is a kind of beta blocker." in prompt
    # A drug of the class that no passage names is not brought in.
    assert "atenolol" not in prompt
    # No class asked about, no note.
    assert "Drug class note" not in assistant.build_prompt("What is the dose of warfarin?", chosen)


def test_a_class_name_inside_another_word_is_not_a_class():
    assert assistant.classes_asked("Is the carburetor fine?") == []
    assert [name for name, _drugs in assistant.classes_asked("Any ARBs or statins?")] == [
        "arb",
        "statin",
    ]


def test_every_class_member_is_in_the_drug_dictionary():
    from medextract.dictionary import dictionary

    known = dictionary().generics
    for names, members in assistant.drug_classes():
        assert names and members
        for drug in members:
            assert drug in known, f"{drug} ({names[0]}) is not in drug_dictionary.txt"
