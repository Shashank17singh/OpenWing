import pytest


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """Isolate OPENWING_DATA_DIR per test so real user data is never touched."""
    monkeypatch.setenv("OPENWING_DATA_DIR", str(tmp_path))
