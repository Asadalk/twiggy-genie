"""The app must not start without a real token secret (red-team L6)."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from twiggy.config import Settings

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("value", [None, "", "short"])
def test_missing_empty_or_short_secret_is_an_error_that_prints_no_values(monkeypatch, value):
    monkeypatch.delenv("TOKEN_HASH_PEPPER")
    if value is not None:
        monkeypatch.setenv("TOKEN_HASH_PEPPER", value)
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:hunter2@host/db")
    with pytest.raises(ValidationError) as e:
        Settings(_env_file=None)
    assert "token_hash_pepper" in str(e.value) and "hunter2" not in str(e.value)
    assert not value or value not in str(e.value).replace("too_short", "")


def test_the_app_itself_does_not_start_without_it(tmp_path):
    env = {k: v for k, v in os.environ.items() if k != "TOKEN_HASH_PEPPER"} | {"PYTHONPATH": str(ROOT)}
    r = subprocess.run([sys.executable, "-c", "import twiggy.main"], check=False, cwd=tmp_path, env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "token_hash_pepper" in r.stderr


def test_unfilled_env_example_is_not_accepted_and_lists_only_settings_we_use(monkeypatch):
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    with pytest.raises(ValidationError) as e:
        Settings(_env_file=ROOT / ".env.example")                # a comment must not become the secret
    assert [x["loc"] for x in e.value.errors()] == [("token_hash_pepper",)]
    lines = (ROOT / ".env.example").read_text(encoding="utf8").splitlines()
    names = {ln.split("=")[0].lower() for ln in lines if ln and not ln.startswith("#")}
    assert names <= set(Settings.model_fields)


def test_every_setting_is_used_somewhere():
    code = "".join(p.read_text(encoding="utf8") for d in ("twiggy", "evals") for p in (ROOT / d).glob("*.py"))
    assert not [f for f in Settings.model_fields if f"settings.{f}" not in code]
