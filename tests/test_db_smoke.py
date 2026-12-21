import pytest

from twiggy.db import connect

pytestmark = pytest.mark.usefixtures("isolated_schema")


def test_seeded_in_isolated_schema():
    with connect() as c:
        assert c.execute("select count(*) n from dishes").fetchone()["n"] == 3000
        assert c.execute("select count(*) n from restaurants where injection_suspected").fetchone()["n"] == 8
