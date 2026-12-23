"""
Translations of the user interface.
"""

from __future__ import annotations

import gettext
import sys
from pathlib import Path

DOMAIN = "io.github.erenseymen.android-tv-remote"


def _locale_dir() -> str | None:
    """Find the translations below the prefix this package is installed in."""
    prefixes = [*Path(__file__).resolve().parents, Path(sys.prefix)]
    for prefix in prefixes:
        directory = prefix / "share" / "locale"
        if any(directory.glob(f"*/LC_MESSAGES/{DOMAIN}.mo")):
            return str(directory)
    return None


_translations = gettext.translation(DOMAIN, _locale_dir(), fallback=True)

_ = _translations.gettext
ngettext = _translations.ngettext


def N_(text: str) -> str:
    """Mark a text for translation where it is defined; translate it with _() where it is shown."""
    return text
