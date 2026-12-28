"""share/<app>/settings: a line the App service (settings.c) refuses takes the
app's whole settings page away, so every shipped line has to fit its limits."""
import re

import pytest

import nac_payload as payload

SOURCE = (payload.NAC / "apps/appserver/src/settings.c").read_text(encoding="utf-8")
KEY, DEFAULT, LABEL = map(int, re.search(r"char key\[(\d+)\], def\[(\d+)\], label\[(\d+)\];", SOURCE).groups())
FILES = sorted((payload.NAC / "apps").glob("*/share/*/settings"))


@pytest.mark.parametrize("path", FILES, ids=lambda p: p.parent.name)
def test_every_setting_fits(path):
    lines = [line for line in path.read_text(encoding="utf-8").splitlines()
             if line.strip() and not line.startswith("#") and not re.match(r"[a-z]+=", line)]
    assert lines
    for line in lines:
        found = re.fullmatch(r'([A-Z]\w*)\s+(bool|int|enum)\s+(\S+)\s+(\S+)\s+"([^"]+)"\s*', line)
        assert found, line
        # each buffer also holds the ending zero
        assert len(found[1].encode()) < KEY and len(found[4].encode()) < DEFAULT, line
        assert len(found[5].encode()) < LABEL, f"label of {len(found[5].encode())} bytes, at most {LABEL - 1}: {line}"
