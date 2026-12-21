"""Companies settings: where the favorites file lives.

Read when called, never at import (the ``web`` command runs ``core.settings.load_env()`` before
the first request builds the service).

- ``FAVORITES_PATH``: the favorites JSON file. Unset or blank: ``~/.review_viewer/favorites.json``
  in the home folder of the user running the web app (the behaviour before this setting). Spaces
  around the value are left out. A ``~`` at the start is the home folder; a relative path is from
  the current folder, like ``STORAGE_BASE_DIR``. The container points it at a file on a named
  volume so the favorites outlive the container. A path that is a folder makes the feature not
  ready (``service.py``); ``doctor`` keeps a copy of this rule (a test keeps the two equal).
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
    """``FAVORITES_PATH`` (spaces around it left out, ``~`` expanded), or ``home_favorites_path()``
    when unset or blank."""
    raw = (core_settings.optional(FAVORITES_PATH) or "").strip()
    if not raw:
        return home_favorites_path()
    return Path(raw).expanduser()
