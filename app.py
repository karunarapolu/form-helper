"""Compatibility launcher for the application package."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from form_helper.app import app


if __name__ == "__main__":
    app.run(os.environ.get("HOST") or "127.0.0.1", int(os.environ.get("PORT") or 8080), threaded=True)
