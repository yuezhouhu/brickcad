import os

import pytest

# (a call's answer from the run before: tested in its own processes, test_replay.py; in here every call is worked out)
os.environ.setdefault("BRICKCAD_REPLAY", "0")
# (what the Python processes the tests start print is read as utf-8; on Windows they would write the ANSI code page)
os.environ.setdefault("PYTHONIOENCODING", "utf-8")
from brickcad.ldraw import Library
from brickcad.analysis import Analyzer


@pytest.fixture(scope="session")
def lib():
    return Library()


@pytest.fixture(scope="session")
def analyzer(lib):
    return Analyzer(lib)
