"""A translation of the NAC settings page counts only when it is installed (app.toml) and can be
chosen (LANGUAGE in the App service's settings). nac/webapp/test/lang.test.cjs checks the texts."""
import json
import re

import nac_payload as payload
from nac_manager import remote_files as rf

SHARE = payload.NAC / "apps/appserver/share/appserver"
FILES = sorted(SHARE.glob("lang-*.json"))


def test_every_translation_is_installed_and_can_be_chosen():
    codes = [path.stem.removeprefix("lang-") for path in FILES]
    assert {"hu", "pl", "ru"} <= set(codes)
    installed = [rel for rel in payload.APPS["appserver"] if "/lang-" in rel]
    assert sorted(installed) == [f"share/appserver/{path.name}" for path in FILES]
    choices = re.search(r"^LANGUAGE\s+enum\s+(\S+)\s+auto\s", (SHARE / "settings").read_text(encoding="utf-8"), re.M)
    assert sorted(choices[1].split("|")) == sorted(["auto", "en", *codes])


def test_translations_can_be_copied_and_read():
    for path in FILES:
        data = path.read_bytes().replace(b"\r\n", b"\n")
        assert rf.lines_of(data)  # UTF-8, ends with a newline
        assert len(data.decode("utf-8")) <= 65000  # the page takes replies up to 65536 characters
        assert isinstance(json.loads(data)["texts"], dict)
