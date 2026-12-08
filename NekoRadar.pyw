"""Double-click launcher (no console window): starts the NekoRadar desktop app."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from nekoradar.gui.app import main  # noqa: E402

sys.exit(main())
