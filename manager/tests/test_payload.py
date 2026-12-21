"""The install layout shared by the Windows manager and USB packages."""
import pytest

import nac_payload as payload
from nac_manager import remote_files, usbupdate


def test_fresh_payload_matches_manager_and_app_inputs(tmp_path):
    root = payload.assemble(tmp_path / "payload")
    assert usbupdate.APPS == payload.APPS
    assert payload.CATALOG["aawifi"]["requires"] == ["aanav"]
    expected = {path.lstrip("/") for path in remote_files.all_files()}
    assert {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()} == expected
    for rel, src in payload.sources().items():
        assert (root / rel).read_bytes() == remote_files.read("/" + rel) == src.read_bytes()
    for app, files in payload.APPS.items():
        folder = payload.NAC / "apps" / app
        for group in ("start.d", "bin", "etc", "share"):
            for p in (folder / group).rglob("*"):
                if p.is_file():
                    assert p.relative_to(folder).as_posix() in files


def test_assembly_refreshes_changed_files_and_leaves_strays_alone(tmp_path):
    root = payload.assemble(tmp_path)
    page = root / payload.CUSTOM / payload.PAGE
    page.write_bytes(b"old")
    payload.assemble(root)
    assert page.read_bytes() == (payload.NAC / "webapp/dist/nac-page.js").read_bytes()
    stray = root / "unexpected"
    stray.write_bytes(b"preserve")
    page.write_bytes(b"old")
    payload.assemble(root)
    assert page.read_bytes() == (payload.NAC / "webapp/dist/nac-page.js").read_bytes()
    assert stray.read_bytes() == b"preserve"


def test_assembly_skips_a_tool_that_is_not_built_yet(tmp_path, monkeypatch):
    monkeypatch.setattr(payload, "TOOLS", (*payload.TOOLS, "nac-new"))
    monkeypatch.setattr(payload, "PROGRAMS", [*payload.PROGRAMS, "nac-new"])
    root = payload.assemble(tmp_path)
    assert (root / payload.CUSTOM / payload.PAGE).is_file()
    assert not (root / payload.CUSTOM / "bin/nac-new").exists()
    stale = root / payload.CUSTOM / "bin/nac-new"
    stale.write_bytes(b"old build")
    payload.assemble(root)
    assert not stale.exists()


@pytest.mark.parametrize("rel", ["bin/../x", "/etc/config", "bin//x", "etc/../../outside", "other/x"])
def test_manifest_rejects_bad_paths(tmp_path, rel):
    app = tmp_path / "test"
    app.mkdir()
    (app / "app.toml").write_text(f'name="Sample"\norder=1\nfiles=["{rel}"]\n')
    with pytest.raises(ValueError, match="invalid install path"):
        payload.read_apps(tmp_path)


def test_manifest_rejects_duplicate_ownership(tmp_path):
    for app in ("one", "two"):
        (tmp_path / app).mkdir()
        (tmp_path / app / "app.toml").write_text('name="Sample"\norder=1\nfiles=["bin/test"]\n')
    with pytest.raises(ValueError, match="owned by both"):
        payload.read_apps(tmp_path)
