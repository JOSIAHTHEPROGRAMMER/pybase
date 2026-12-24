import pytest


@pytest.fixture(autouse=True)
def isolated_working_folder(tmp_path, monkeypatch):
    """
    Run every test in its own temporary folder. Several tests delete "data",
    which must never be the real database in the project.
    """
    monkeypatch.chdir(tmp_path)