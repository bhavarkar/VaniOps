"""VaniOps backend ASGI entry point (Milestone M1).

Preserves ``uvicorn main:app`` compatibility while keeping module imports
free of Google Cloud client initialization or network calls.
"""

from app.factory import create_app

app = create_app()
