"""Published sources: what is loaded, what a question reads, how it is shown."""

import gzip
import json

import pytest

from medextract import assistant, library
from test_api_and_llm import _client
from test_assistant import _model

_LABELS = [
    {
        "id": "fda-label:aaa",
        "kind": "label",
        "publisher": "U.S. Food and Drug Administration",
        "title": "FDA drug label: metoprolol succinate, oral",
        "dated": "2026-06-29",
        "url": "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=aaa",
        "license": "Public domain (CC0 1.0, openFDA)",
        "drugs": ["metoprolol"],
        "sections": [
            {
                "heading": "Dosage and administration",
                "text": "Hypertension: the usual initial dosage is 25 to 100 mg daily in a "
                "single dose. Dosages above 400 mg per day have not been studied.",
            },
            {
                "heading": "Drug interactions",
                "text": "Digitalis glycosides and beta blockers slow atrioventricular "
                "conduction and decrease heart rate. Monitor heart rate and PR interval.",
            },
        ],
    },
    {
        "id": "fda-label:bbb",
        "kind": "label",
        "publisher": "U.S. Food and Drug Administration",
        "title": "FDA drug label: warfarin sodium, oral",
        "dated": "2026-06-30",
        "url": "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=bbb",
        "license": "Public domain (CC0 1.0, openFDA)",
        "drugs": ["warfarin"],
        "sections": [
            {
                "heading": "Drug interactions",
                "text": "NSAIDs including ibuprofen increase the risk of bleeding when "
                "taken with warfarin. Monitor INR more often.",
            }
        ],
    },
    # No link: cannot be checked, so it is never offered.
    {
        "id": "x:no-link",
        "kind": "label",
        "title": "A label with no address",
        "url": "",
        "license": "Public domain",
        "drugs": ["atenolol"],
        "sections": [{"heading": "Dosage", "text": "atenolol 50 mg daily"}],
    },
    # No license: not shown to be free to use, so it is never offered.
    {
        "id": "x:no-license",
        "kind": "study",
        "title": "A study with no license",
        "url": "https://example.org/study",
        "license": "",
        "drugs": ["atenolol"],
        "sections": [{"heading": "Results", "text": "atenolol lowered heart rate"}],
    },
]


@pytest.fixture(autouse=True)
def shelf(tmp_path, monkeypatch):
    folder = tmp_path / "library"
    folder.mkdir()
    with gzip.open(folder / "test.jsonl.gz", "wt", encoding="utf-8") as out:
        for label in _LABELS:
            out.write(json.dumps(label) + "\n")
    monkeypatch.setenv(library.LIBRARY_ENV, str(folder))
    monkeypatch.setattr(assistant, "WAKE_SECONDS", 0.0)
    monkeypatch.setattr(assistant, "EMBED_WAKE_SECONDS", 0.0)
    monkeypatch.setattr(assistant, "_WAKE_PAUSE", 0.0)
    return folder


@pytest.fixture
def singh(sample_extractions):
    return sample_extractions[0]["case-singh-scan"]


def test_a_document_without_a_link_or_a_license_is_not_offered():
    assert [document.id for document in library.documents()] == ["fda-label:aaa", "fda-label:bbb"]
    assert library.summary() == {"documents": 2, "labels": 2, "papers": 0, "drugs": 2}


def test_a_question_reads_only_the_drugs_it_names(singh):
    assert library.drugs_asked("What is the most metoprolol a day?") == ["metoprolol"]
    # A brand is its generic.
    assert library.drugs_asked("Does Coumadin interact with ibuprofen?") == ["warfarin"]
    # A class means the drugs of that class on this packet, not the whole class.
    assert library.drugs_asked("What do beta blockers interact with?", singh) == ["metoprolol"]
    assert library.drugs_asked("What do beta blockers interact with?") == []
    assert library.drugs_asked("How is she doing?", singh) == []
    found = library.passages(["warfarin"])
    assert found and all(item.document.id == "fda-label:bbb" for item in found)


def test_a_published_answer_carries_its_source_and_never_reads_the_packet(singh, monkeypatch):
    sent = _model(monkeypatch, "Dosages above 400 mg per day have not been studied [1].")
    result = library.ask(singh, "What is the highest daily dose of metoprolol?")
    assert result["scope"] == "published" and result["found"]
    used = [source for source in result["sources"] if source["used"]]
    assert used and used[0]["kind"] == "published"
    assert used[0]["url"] == "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid=aaa"
    assert used[0]["title"] == "FDA drug label: metoprolol succinate, oral"
    assert used[0]["heading"] == "Dosage and administration"
    assert used[0]["dated"] == "2026-06-29" and "Public domain" in used[0]["license"]
    assert all(source["page"] is None for source in result["sources"])
    prompt = sent[0]["body"]["messages"][1]["content"]
    system = sent[0]["body"]["messages"][0]["content"]
    assert "published drug references" in system
    assert "(FDA drug label: metoprolol succinate, oral, Dosage and administration)" in prompt
    # Nothing of the patient's packet goes with a published question.
    assert "Singh" not in prompt and "Andre Wallace" not in prompt and "(page " not in prompt


def test_without_a_medication_named_the_model_is_not_asked(singh, monkeypatch):
    sent = _model(monkeypatch, "unused")
    result = library.ask(singh, "What is a safe dose?")
    assert result["answer"] == library.NOT_FOUND and not result["asked_model"]
    assert "Name a medication" in result["notes"][0]
    assert sent == []


def test_not_found_in_the_sources_is_said_in_those_words(singh, monkeypatch):
    _model(monkeypatch, "The passages do not say. Not found in the published sources")
    result = library.ask(singh, "Does warfarin interact with ibuprofen?")
    assert result["answer"] == library.NOT_FOUND and not result["found"]


def test_a_number_that_is_in_no_source_is_pointed_out(singh, monkeypatch):
    _model(monkeypatch, "The most is 900 mg a day [1].")
    result = library.ask(singh, "What is the highest daily dose of metoprolol?")
    assert any("900" in note and "Go by the source." in note for note in result["notes"])


def test_the_route_takes_the_choice_and_the_packet_stays_the_default(tmp_path, monkeypatch):
    _model(monkeypatch, "Monitor INR more often [1].")
    client = _client(tmp_path)
    assert client.get("/api/cases/mini-case").json()["assistant"]["published"] == {
        "documents": 2,
        "labels": 2,
        "papers": 0,
        "drugs": 2,
    }
    asked = client.post(
        "/api/cases/mini-case/ask",
        json={"question": "Does warfarin interact with ibuprofen?", "scope": "published"},
    )
    assert asked.status_code == 200 and asked.json()["scope"] == "published"
    assert asked.json()["sources"][0]["url"].startswith("https://dailymed.nlm.nih.gov/")
    plain = client.post("/api/cases/mini-case/ask", json={"question": "What dose of lisinopril?"})
    assert plain.json()["scope"] == "packet"
    wrong = client.post(
        "/api/cases/mini-case/ask", json={"question": "What dose?", "scope": "the internet"}
    )
    assert wrong.status_code == 422


def test_the_library_in_the_repository_is_checkable(monkeypatch):
    """Every document shipped has a link to its publisher, a license and a date."""

    monkeypatch.delenv(library.LIBRARY_ENV)
    shipped = library.documents()
    assert len(shipped) > 500
    for document in shipped:
        assert document.dated and document.sections and (document.drugs or document.topics)
        if document.kind == "label":
            assert document.url.startswith(
                "https://dailymed.nlm.nih.gov/dailymed/drugInfo.cfm?setid="
            )
            assert document.license.startswith("Public domain")
        else:
            # A paper: from PubMed Central, under a license that allows reuse
            # in a commercial product.
            assert document.url.startswith("https://pmc.ncbi.nlm.nih.gov/articles/PMC")
            assert document.license.startswith(
                ("Public domain", "CC BY ", "CC BY-SA ", "CC BY-ND ")
            )
    assert sum(document.kind != "label" for document in shipped) >= 6


_GUIDE = {
    "id": "pmc:PMC1",
    "kind": "guideline",
    "publisher": "MMWR Recommendations and Reports",
    "title": "Dowell and others. A guideline for prescribing opioids. MMWR 2022",
    "dated": "2022",
    "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC1/",
    "license": "Public domain (CC0 1.0)",
    "drugs": [],
    "topics": ["opioid", "opioids"],
    "sections": [
        {
            "heading": "Recommendations",
            "text": "Clinicians should use particular caution when prescribing opioid pain "
            "medication and benzodiazepines concurrently.",
        }
    ],
}


def test_a_paper_is_read_when_its_topic_is_asked_about(shelf, singh, monkeypatch):
    with gzip.open(shelf / "papers.jsonl.gz", "wt", encoding="utf-8") as out:
        out.write(json.dumps(_GUIDE) + "\n")
    assert library.summary() == {"documents": 3, "labels": 2, "papers": 1, "drugs": 2}
    # No drug is named, only the topic.
    assert [d.id for d in library.documents_asked("Are opioids safe with a benzo?", [])] == [
        "pmc:PMC1"
    ]
    # A question about something else does not read it.
    assert (
        library.documents_asked("What is the most metoprolol a day?", ["metoprolol"])[0].id
        == "fda-label:aaa"
    )
    assert all(
        d.id != "pmc:PMC1"
        for d in library.documents_asked("What is the most metoprolol a day?", ["metoprolol"])
    )
    _model(monkeypatch, "Use particular caution when prescribing them concurrently [1].")
    result = library.ask(singh, "What does the guideline say about opioids with benzodiazepines?")
    used = [source for source in result["sources"] if source["used"]]
    assert used[0]["document_kind"] == "guideline"
    assert used[0]["url"] == "https://pmc.ncbi.nlm.nih.gov/articles/PMC1/"
    assert used[0]["license"] == "Public domain (CC0 1.0)"


def test_a_paper_whose_license_does_not_allow_it_stops_the_build():
    import importlib.util
    from pathlib import Path

    spec = importlib.util.spec_from_file_location(
        "build_library_papers",
        Path(__file__).resolve().parents[1] / "scripts" / "build_library_papers.py",
    )
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)

    def article(license_address: str) -> bytes:
        return (
            "<pmc-articleset><article><front><journal-meta><journal-title-group>"
            "<journal-title>A Journal</journal-title></journal-title-group></journal-meta>"
            "<article-meta><article-id pub-id-type='doi'>10.1/x</article-id>"
            "<title-group><article-title>A study</article-title></title-group>"
            "<contrib-group><contrib contrib-type='author'><name><surname>Rao</surname></name>"
            "</contrib></contrib-group><pub-date><year>2021</year></pub-date><history><date><year>2019</year></date></history>"
            f"<permissions><license xmlns:xlink='http://www.w3.org/1999/xlink' "
            f"xlink:href='{license_address}'><license-p>Terms.</license-p></license>"
            "</permissions><abstract><p>What was found.</p></abstract></article-meta></front>"
            "<body><sec><title>Results</title><p>Risk rose <xref>1</xref> with dose.</p></sec>"
            "<sec><title>References</title><p>Not kept.</p></sec></body></article>"
            "</pmc-articleset>"
        ).encode()

    entry = {"pmcid": "PMC7", "kind": "study", "topics": ["dose"], "drugs": []}
    kept = build.read(article("https://creativecommons.org/licenses/by/4.0/"), entry)
    assert kept["license"] == "CC BY 4.0"
    assert kept["title"] == "Rao. A study. A Journal 2021"
    assert kept["url"] == "https://pmc.ncbi.nlm.nih.gov/articles/PMC7/"
    assert [part["heading"] for part in kept["sections"]] == ["Summary", "Results"]
    assert kept["sections"][1]["text"] == "Risk rose with dose."
    with pytest.raises(build.NotFree, match="PMC7 is left out"):
        build.read(article("https://creativecommons.org/licenses/by-nc/4.0/"), entry)
    with pytest.raises(build.NotFree):
        build.read(article("https://example.org/all-rights-reserved"), entry)


def test_a_section_asked_about_is_looked_at_even_without_its_words(singh, monkeypatch):
    # "together" shares no word with the interactions passage of the label.
    found = library.passages(["metoprolol"])
    chosen, _lookup, _notes = library.retrieve("Can metoprolol be taken together?", found)
    assert any(item.heading == "Drug interactions" for item in chosen)


def test_the_models_own_words_for_nothing_found_are_made_plain(singh, monkeypatch):
    _model(monkeypatch, "The provided passages do not contain information about colour. [1]")
    result = library.ask(singh, "What colour is metoprolol?")
    assert result["answer"] == library.NOT_FOUND and not result["found"]
    assert not any(source["used"] for source in result["sources"])
