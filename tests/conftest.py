import pytest

import stratz


@pytest.fixture(autouse=True)
def no_stratz_retry_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """STRATZ server errors are retried after 5 and 15 seconds (stratz.post_graphql); tests that make STRATZ fail
    must not wait for real."""
    monkeypatch.setattr(stratz.time, "sleep", lambda seconds: None)
