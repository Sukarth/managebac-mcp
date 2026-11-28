from pathlib import Path

import pytest
from bs4 import BeautifulSoup

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def soup():
    def load(name: str) -> BeautifulSoup:
        return BeautifulSoup((FIXTURES / name).read_text(encoding="utf-8"), "html.parser")

    return load
