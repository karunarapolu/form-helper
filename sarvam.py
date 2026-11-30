"""Compatibility launcher for the Sarvam API self-test."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from form_helper.sarvam import self_test


if __name__ == "__main__":
    self_test()
