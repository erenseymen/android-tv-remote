"""Setup script for android-tv-remote."""
import os
import subprocess
from pathlib import Path

from setuptools import setup
from setuptools.command.install import install

APP_ID = "io.github.erenseymen.android-tv-remote"
DESKTOP_FILE = f"data/{APP_ID}.desktop"
METAINFO_FILE = f"data/{APP_ID}.metainfo.xml"


def _msgfmt(output, *args):
    """Run msgfmt; return the output file, or None without gettext (the app is then in English)."""
    os.makedirs(os.path.dirname(output), exist_ok=True)
    try:
        subprocess.run(["msgfmt", *args, "-o", output], check=True)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        print(f"warning: no translations in {output}: {e}")
        return None
    return output


def translated_data_files():
    """Compile po/*.po, and add the translations to the desktop entry and the metainfo."""
    files = []
    for lang in Path("po/LINGUAS").read_text().split() if os.path.exists("po/LINGUAS") else []:
        directory = f"share/locale/{lang}/LC_MESSAGES"
        catalog = _msgfmt(f"build/i18n/{directory}/{APP_ID}.mo", f"po/{lang}.po")
        if catalog:
            files.append((directory, [catalog]))
    desktop = metainfo = None
    if files:
        desktop = _msgfmt(f"build/i18n/{APP_ID}.desktop", "--desktop", "-d", "po", f"--template={DESKTOP_FILE}")
        metainfo = _msgfmt(f"build/i18n/{APP_ID}.metainfo.xml", "--xml", "-d", "po", f"--template={METAINFO_FILE}")
    return files + [
        ("share/applications", [desktop or DESKTOP_FILE]),
        ("share/metainfo", [metainfo or METAINFO_FILE]),
    ]


class PostInstallCommand(install):
    """Post-installation: compile GSettings schemas."""
    def run(self):
        install.run(self)
        # Compile GSettings schemas
        schema_dir = os.path.join(self.install_data, 'share/glib-2.0/schemas')
        if os.path.isdir(schema_dir):
            try:
                subprocess.run(['glib-compile-schemas', schema_dir], check=True)
            except (subprocess.CalledProcessError, FileNotFoundError):
                pass  # glib-compile-schemas not available or failed

setup(
    data_files=[
        *translated_data_files(),
        ("share/icons/hicolor/scalable/apps", [
            "data/icons/hicolor/scalable/apps/io.github.erenseymen.android-tv-remote.svg"
        ]),
        ("share/glib-2.0/schemas", ["data/io.github.erenseymen.android-tv-remote.gschema.xml"]),
        ("share/io.github.erenseymen.android-tv-remote/icons/material", [
            "data/icons/material/fiber_manual_record-symbolic.svg",
            "data/icons/material/keyboard_arrow_down-symbolic.svg",
            "data/icons/material/keyboard_arrow_left-symbolic.svg",
            "data/icons/material/keyboard_arrow_right-symbolic.svg",
            "data/icons/material/keyboard_arrow_up-symbolic.svg",
        ]),
    ],
    cmdclass={
        'install': PostInstallCommand,
    },
)
