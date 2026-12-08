"""Double-click launcher (no console window): starts the NekoDeals desktop app."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from nekodeals.gui.app import main  # noqa: E402

sys.exit(main())
