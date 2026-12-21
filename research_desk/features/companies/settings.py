"""Companies settings: where the favorites file lives.

Read when called, never at import (the ``web`` command runs ``core.settings.load_env()`` before
the first request builds the service).

- ``FAVORITES_PATH``: the favorites JSON file. Unset or blank: ``~/.review_viewer/favorites.json``
  in the home folder of the user running the web app (the behaviour before this setting). A ``~``
  at the start is the home folder; a relative path is from the current folder, like
  ``STORAGE_BASE_DIR``. The container points it at a file on a named volume so the favorites
  outlive the container.
"""
from __future__ import annotations

from pathlib import Path

from research_desk.core import settings as core_settings

FAVORITES_PATH = "FAVORITES_PATH"
HOME_FOLDER = ".review_viewer"
FILE_NAME = "favorites.json"


def home_favorites_path() -> Path:
    """``~/.review_viewer/favorites.json``: the favorites file when ``FAVORITES_PATH`` is unset."""
    return Path.home() / HOME_FOLDER / FILE_NAME


def favorites_path() -> Path:
    """``FAVORITES_PATH`` (``~`` expanded), or ``home_favorites_path()`` when unset or blank."""
    raw = core_settings.optional(FAVORITES_PATH)
    if raw is None or not raw.strip():
        return home_favorites_path()
    return Path(raw).expanduser()
