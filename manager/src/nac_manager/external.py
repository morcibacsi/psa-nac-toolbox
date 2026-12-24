"""Releases of other people's add-ons on GitHub: find the newest, download it
and keep it, so that installing needs no internet (docs/development/EXTERNAL_PATCHES_PLAN.md).

A release is kept as the source zip of its commit, <tag>.zip. GitHub writes the
commit into the zip's comment.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

CACHE = Path.home() / ".nac-manager" / "external"
COMMIT = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
MAX_SIZE = 300 * 1024 * 1024


class ExternalError(RuntimeError):
    """Something the user can read: no internet, a bad file, a refusal."""


@dataclass(frozen=True)
class Remote:
    tag: str
    commit: str


def _open(url: str, accept: str = "application/vnd.github+json", timeout: float = 20.0):
    try:
        return urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": accept}), timeout=timeout)
    except urllib.error.HTTPError as e:
        why = "GitHub's hourly limit is reached, try again later" if e.code in (403, 429) else f"GitHub answered {e.code}"
        raise ExternalError(why) from e
    except OSError as e:
        raise ExternalError(f"GitHub can't be reached: {getattr(e, 'reason', e)}") from e


def newest(repo: str) -> Remote:
    """The newest release of *repo* ("owner/name")."""
    try:
        with _open(f"https://api.github.com/repos/{repo}/releases/latest") as r:
            tag = str(json.load(r)["tag_name"])
        if not TAG.fullmatch(tag):
            raise ExternalError(f"The newest release has an unusable name: {tag[:60]!r}")
        with _open(f"https://api.github.com/repos/{repo}/commits/{tag}", "application/vnd.github.sha") as r:
            commit = r.read(200).decode("ascii", "replace").strip()
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ExternalError(f"GitHub's answer can't be used: {e}") from e
    if not COMMIT.fullmatch(commit):
        raise ExternalError("GitHub didn't name the release's commit")
    return Remote(tag, commit)


def zip_commit(path: Path) -> str:
    """The commit a GitHub source zip was made from ("": not one). Checks the whole file."""
    try:
        with zipfile.ZipFile(path) as z:
            if bad := z.testzip():
                raise ExternalError(f"{path.name} is damaged ({bad})")
            commit = z.comment.decode("ascii", "replace").strip()
    except (OSError, zipfile.BadZipFile, NotImplementedError, RuntimeError) as e:
        if isinstance(e, ExternalError):
            raise
        raise ExternalError(f"{path.name} isn't a usable zip file: {e}") from e
    return commit if COMMIT.fullmatch(commit) else ""


def folder(repo: str) -> Path:
    return CACHE / repo.rsplit("/", 1)[-1]


def kept(repo: str) -> list[Path]:
    """The downloaded releases, the last downloaded first."""
    try:
        return sorted(folder(repo).glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []


def download(repo: str, remote: Remote, progress: Callable[[int], None] = lambda n: None) -> Path:
    """The release's zip in the cache, downloaded unless it is there already.
    *progress* gets the bytes so far."""
    target = folder(repo) / f"{remote.tag}.zip"
    if target.is_file():
        try:
            if zip_commit(target) == remote.commit:
                return target
        except ExternalError:
            pass  # damaged: get it again
    part = target.with_suffix(".part")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with _open(f"https://codeload.github.com/{repo}/zip/{remote.commit}", "*/*", 60.0) as r, part.open("wb") as f:
            size = 0
            while chunk := r.read(256 * 1024):
                size += len(chunk)
                if size > MAX_SIZE:
                    raise ExternalError("The release is unexpectedly large")
                f.write(chunk)
                progress(size)
        if zip_commit(part) != remote.commit:
            raise ExternalError("The downloaded file isn't the release's commit")
        part.replace(target)
    except OSError as e:
        raise ExternalError(f"The download failed: {e}") from e
    finally:
        part.unlink(missing_ok=True)
    return target
