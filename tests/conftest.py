import pytest

from medextract.pipeline import extract_samples


@pytest.fixture(scope="session")
def sample_extractions(tmp_path_factory):
    destination = tmp_path_factory.mktemp("outputs")
    extractions = extract_samples(provider="offline", destination=destination)
    by_id = {item.case_id: item for item in extractions}
    return by_id, destination
