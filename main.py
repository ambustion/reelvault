"""ReelVault — DIT Footage Offload & Verification Studio entry point."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow
from ui.theme import STUDIO_QSS


def resolve_data_dir(app_root: Path) -> Path:
    """Use portable <repo>/data for source checkouts, or user app-data when pip-installed."""
    parts_lower = {p.lower() for p in app_root.parts}
    if "site-packages" not in parts_lower and "dist-packages" not in parts_lower:
        return app_root / "data"
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "ReelVault"
    return Path.home() / ".reelvault"


def main() -> int:
    app_root = Path(__file__).resolve().parent
    data_dir = resolve_data_dir(app_root)

    app = QApplication(sys.argv)
    app.setApplicationName("ReelVault")
    app.setOrganizationName("ReelVault")
    app.setStyleSheet(STUDIO_QSS)

    window = MainWindow(app_root=app_root, data_dir=data_dir)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
