"""Starts Batsy for Windows without a console window: pythonw Batsy.pyw (install.ps1 makes the shortcuts)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from batsywin.main import main  # noqa: E402

main()
