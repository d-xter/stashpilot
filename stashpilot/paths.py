"""Where things are kept. Settings and downloads stay beside the program, outside git."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = Path(__file__).resolve().parent / "assets"
