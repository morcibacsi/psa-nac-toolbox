# Making a release

Every release has the manager and the apps under one number, also when only one of them
changed. The manager's zip contains the apps, so the two always belong together, and the text
says who has to update.

| File | |
|---|---|
| `nac-manager-<number>.zip` | `nac-manager.exe` with the NAC's files in `payload/` beside it |
| `nac-release-<number>.tar.gz` | the apps, for a USB stick or the manager |
| `SHA256SUMS.txt` | checksums of both |

The number is a whole one and always goes up: the NAC refuses apps with a lower number than it has.

## Test builds

Numbers from 9000 on are for trying things on your own NAC. Count them up (9001, 9002, ...) and
never tag them, so that the releases on GitHub stay without gaps:

```powershell
python tools/make_usb_update.py --release 9001
```

Any release below 9000 replaces a test build, from a USB stick or the NAC page, without
`nac-allow-older.txt` or a question. So after 9003 you install the real 27, and the next test
build is 9004. Only an older test build is still refused (USB) or asked about (NAC page).

- This needs a USB updater and a NAC page that know the rule. Older ones treat 27 as older than
  9003: use the manager, or `nac-allow-older.txt`.
- Don't leave a stick with a release in the car while you try a test build: it replaces it.

The rule is `TEST_FROM` in `nac/apps/usbupdate/start.d/40-usbupdate.sh` and in
`nac/webapp/src/model.js`.

## Steps

1. When something under `nac/` changed: commit it, run `python tools/build_nac.py --all`
   (everything, not only what changed), and commit the programs. GitHub can't build them, it takes them from `nac/prebuilt/`.
2. Make the files and try them on a NAC:

   ```powershell
   python tools/make_release.py 22
   ```

   They are in `dist/release-22/`, with a draft of the text in `NOTES.md`.
3. Push `main`, then the tag:

   ```powershell
   git push origin main
   ```
   ```powershell
   git tag v22
   ```
   ```powershell
   git push origin v22
   ```

4. The action [Release](../../.github/workflows/release.yml) runs the tests, makes the same
   files and leaves a **draft** under Releases, which only you can see. Edit the text, tick
   **Set as a pre-release** if it hasn't been tried in a car, and press **Publish release**.

5. Publishing starts the action [Downloads](../../.github/workflows/downloads.yml). It puts the
   newest release's apps and `latest.json` in the branch `downloads`, from where the NAC page
   on a phone installs them. The branch has only one commit, replaced each time: don't work in it.
   A pre-release isn't offered there until you turn it into a normal release. To do the same by
   hand: **Actions → Downloads → Run workflow**.

To try the action without making a release: **Actions → Release → Run workflow**. The files
are then attached to that run.

## When it goes wrong

- **The action failed, nothing is published:** fix it, commit, and move the tag:
  `git tag -f v22`, then `git push -f origin v22`.
- **Already published:** don't move the tag. Make the next number.
- **"the NAC programs aren't built from this source":** step 1 was left out.

The manager shows the release number in its title, and with `nac-manager.exe --version`.
