import os

from .app import app


app.run(os.environ.get("HOST") or "127.0.0.1", int(os.environ.get("PORT") or 8080), threaded=True)
