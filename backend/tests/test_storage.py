import pytest
import storage
from config import AppConfig


@pytest.mark.parametrize("document", ["config", "session"])
def test_failed_replacement_preserves_previous_document(monkeypatch, tmp_path, document):
    if document == "config":
        previous = storage.save_config(AppConfig(resume_text="Previous"))
        save_new = lambda: storage.save_config(AppConfig(resume_text="New"))
    else:
        previous = storage.save_session([{"text": "Previous"}], [])
        save_new = lambda: storage.save_session([{"text": "New"}], [])
    before = previous.read_bytes()

    def fail_replace(source, destination):
        assert destination == previous
        assert source.parent == previous.parent
        raise OSError("Simulated disk write failure")

    monkeypatch.setattr(storage.os, "replace", fail_replace)
    with pytest.raises(OSError, match="Simulated disk write failure"):
        save_new()
    assert previous.read_bytes() == before
    assert list(tmp_path.iterdir()) == [previous]
