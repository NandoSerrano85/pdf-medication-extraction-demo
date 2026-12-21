"""The drug dictionary: recognizing names without correcting toward them."""

from medextract.dictionary import closest_drug_name, dictionary, drug_names, generic_for, is_known
from medextract.normalize import normalize_name
from medextract.scorecard import names_found, score_sentences


def test_the_dictionary_file_is_well_formed():
    book = dictionary()
    assert len(book.generics) > 500 and len(book.brands) > 300
    # Every brand points at generics that are themselves listed.
    for brand, parts in book.brands.items():
        assert brand not in book.generics, brand
        assert all(part in book.generics for part in parts), brand
    # Nothing shorter than three letters, and none of the ordinary chart
    # words that were left out on purpose.
    assert all(len(name) >= 3 for name in book.names)
    for word in ("iron", "zinc", "potassium", "calcium", "magnesium", "tears", "at"):
        assert word not in book.names
    # The short correction list is covered, bar the bare word "insulin".
    assert set(drug_names()) - book.generics <= {"insulin"}


def test_names_outside_the_short_list_are_recognized():
    assert "latanoprost" not in drug_names()
    assert is_known("Latanoprost")
    assert names_found("Continue latanoprost qhs both eyes.") == {"latanoprost"}
    assert names_found("Started Cosopt BID OU") == {"cosopt"}
    assert names_found("Follow up in three months.") == set()
    # A name inside a longer word is not a hit.
    assert names_found("The timololish drop") == set()


def test_a_brand_written_alone_becomes_its_generic():
    assert generic_for("Norvasc") == "amlodipine"
    assert normalize_name("Xalatan") == "latanoprost"
    assert normalize_name("Lipitor") == "atorvastatin"
    # A combination product is one name for two drugs. It is kept as written.
    assert generic_for("percocet") is None
    assert normalize_name("Percocet") == "percocet"
    assert normalize_name("Zzzbrand") == "zzzbrand"


def test_a_real_drug_name_is_never_corrected_to_another():
    # Without the dictionary these are near neighbours of short-list names.
    for name in ("glyburide", "nortriptyline", "prednisolone", "hydroxyzine", "clonidine"):
        assert closest_drug_name(name) is None, name
    # A misreading that is no drug at all is still repaired toward the short list.
    assert closest_drug_name("Motformin") == "Metformin"


def test_open_data_scoring_counts_dictionary_names():
    rows = [
        {"text": "Using latanoprost qhs.", "labels": [[6, 17, "DRUG"]]},
        {"text": "On Cosopt and zzzdrop.", "labels": [[3, 9, "DRUG"], [14, 21, "DRUG"]]},
        {"text": "No change today.", "labels": []},
    ]
    score = score_sentences(rows, {})
    assert (score["drug_names"]["tp"], score["drug_names"]["fn"]) == (2, 1)
    assert score["false_alarms"]["with_a_drug_reported"] == 0
