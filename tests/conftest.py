"""Makes the package importable without its Flatpak-only dependencies."""

import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

keystore = ModuleType("gnome_adb_tv_remote.core.keystore")
keystore.ensure_adb_keys_exist = lambda: None
keystore._config_dir = lambda: None
sys.modules[keystore.__name__] = keystore

for name in ("rsa", "pyasn1", "pyasn1.codec", "pyasn1.codec.der", "pyasn1.type", "psutil"):
    try:
        __import__(name)
    except ImportError:
        sys.modules[name] = MagicMock()
