"""Stable Windows launcher for installed and previously built Tauri clients."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))
from controller import Bridge, main

if __name__ == "__main__":
    main()
