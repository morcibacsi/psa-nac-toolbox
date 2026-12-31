"""Tasks-tab PC-free setup: choose the drive, tick apps, set options, write."""

from __future__ import annotations

import tarfile

from nac_manager.actions.setup_usb import SETUP_TASK
from nac_manager.config import AppConfig
from nac_manager.tasks import get_task
from tests.conftest import settle


async def test_setup_usb_task_picks_folder_previews_and_writes_without_connection(tmp_path, monkeypatch):
    from nac_manager.tui import package_picker
    from nac_manager.tui.app import NACManagerApp
    from textual.widgets import Button, Checkbox, Collapsible, Input, OptionList, Select, Static, TabbedContent

    drive = tmp_path / "drive"
    drive.mkdir()
    # Start the folder picker at a temporary tree regardless of the user's home.
    monkeypatch.setattr(package_picker, "_starting_directory", lambda source="", temp=tmp_path: temp)
    cfg = AppConfig()
    cfg.journal.path = str(tmp_path / "j.db")
    app = NACManagerApp(cfg)
    async with app.run_test(size=(160, 55)) as pilot:
        app.query_one(TabbedContent).active = "tasks"
        await pilot.pause()
        tasks = app.query_one("TasksScreen")
        await tasks._show_task(get_task(SETUP_TASK))
        await pilot.pause()
        assert not app.manager.connected
        context = str(app.query_one("#task-context", Static).render())
        assert "Runs on this PC" in context and "no NAC connection" in context
        groups = list(app.query_one("#task-form").query(Collapsible))
        assert len(groups) == 9
        assert all(group.collapsed for group in groups), "app groups start collapsed"
        titles = [str(group.title) for group in groups]
        assert "App service — included, package defaults" in titles
        top_group = next(group for group in groups if str(group.title).startswith("Swipe volume"))

        gen = tasks._form_gen
        field = app.query_one(f"#tp-{gen}-dest", Input)
        run = app.query_one("#btn-task-run", Button)
        assert run.disabled  # no destination yet
        await pilot.click(f"#browse-tp-{gen}-dest")
        await pilot.pause()
        picker = app.screen
        assert isinstance(picker, package_picker.FolderPicker)
        listing = picker.query_one("#folder-picker-list", OptionList)
        assert str(listing.get_option_at_index(0).prompt) == "drive/"
        await pilot.press("enter")
        await pilot.pause()
        assert str(app.screen.query_one("#folder-picker-location", Static).render()) == str(drive)
        await pilot.click("#folder-picker-folder")
        await pilot.pause()
        assert field.value == str(drive)
        assert not run.disabled

        top_group.collapsed = False
        await pilot.pause()
        assert not top_group.collapsed
        configure = app.query_one(f"#tp-{gen}-configure_topswipe", Checkbox)
        enabled = app.query_one(f"#tp-{gen}-set_topswipe_enabled", Checkbox)
        axis = app.query_one(f"#tp-{gen}-set_topswipe_axis", Select)
        enabled.value = True
        axis.value = "y"
        configure.value = True
        preview = app.query_one("#task-preview", Static)
        await settle(pilot, lambda: "Settings applied after install" in str(preview.render()))
        assert "settings selected" in str(top_group.title)
        text = str(preview.render())
        assert "Swipe volume" in text and "ENABLED=1" in text and "AXIS=y" in text, text

        assert await pilot.click("#btn-task-run")
        envelope = drive / "nac-setup"

        def finished() -> bool:
            return not tasks._busy and (envelope / "setup.tar.gz").exists()

        await settle(pilot, finished, timeout=30)
        assert finished(), str(app.query_one("#task-run-status", Static).render())
        assert "Done" in str(app.query_one("#task-run-status", Static).render())
        with tarfile.open(envelope / "setup.tar.gz") as archive:
            patch = archive.extractfile("profile/etc/topswipe.conf").read().decode()
            assert "ENABLED=1" in patch and "AXIS=y" in patch
        # With the envelope on the drive, the form now asks for Replace before another write.
        assert run.disabled
        assert "already exists" in str(app.query_one("#te-tp-%s-force" % gen, Static).render())


async def test_setup_task_fields_have_valid_defaults_and_folder_browse(tmp_path):
    from nac_manager.tui.app import NACManagerApp
    from textual.widgets import Button, Checkbox, Collapsible, Input, TabbedContent

    cfg = AppConfig()
    cfg.journal.path = str(tmp_path / "j.db")
    app = NACManagerApp(cfg)
    async with app.run_test(size=(160, 50)) as pilot:
        app.query_one(TabbedContent).active = "tasks"
        await pilot.pause()
        tasks = app.query_one("TasksScreen")
        task = get_task(SETUP_TASK)
        await tasks._show_task(task)
        await pilot.pause()
        gen = tasks._form_gen
        groups = list(app.query_one("#task-form").query(Collapsible))
        assert [str(g.title) for g in groups] == [
            "App service — included, package defaults",
            "Swipe volume — included, package defaults",
            "Android Auto turns — included, package defaults",
            "Wireless Android Auto — included, package defaults",
            "Android Auto full screen — included, package defaults",
            "Speed limits — included, package defaults",
            "Outside temperature in Android Auto — included, package defaults",
            "Update unlock — included, package defaults",
            "Texts — included, package defaults",
        ]
        assert all(g.collapsed for g in groups)
        # App selection defaults to all; per-app settings are opt-in.
        for app_id in ("appserver", "topswipe", "aanav", "aawifi", "aafs", "aatemp", "speedlimit", "texts", "updateunlock"):
            assert app.query_one(f"#tp-{gen}-include_{app_id}", Checkbox).value is True
            assert app.query_one(f"#tp-{gen}-configure_{app_id}", Checkbox).value is False
        assert app.query_one(f"#tp-{gen}-dest", Input).value == ""
        assert app.query_one(f"#browse-tp-{gen}-dest", Button).display
        # The collapsed heading reflects an app being left out and comes back when included.
        top = groups[1]
        include = app.query_one(f"#tp-{gen}-include_topswipe", Checkbox)
        include.value = False
        await settle(pilot, lambda: "not included" in str(top.title))
        assert str(top.title) == "Swipe volume — not included"
        include.value = True
        await settle(pilot, lambda: str(top.title) == "Swipe volume — included, package defaults")
        assert str(top.title) == "Swipe volume — included, package defaults"
