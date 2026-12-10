"""Command-line entry for the PC disk analyzer; vendor owns the tools package."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from native_pc.inspect_lifecycle_metadata import main

if __name__ == '__main__':
    main()
