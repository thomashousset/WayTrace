"""``python -m services.extractor [--write]``, from backend/: check, or write,
the files derived from the category registry (registry.py): the category
table of docs/SCHEMA.md and the category declarations of frontend/app.js."""
from __future__ import annotations

if __name__ == "__main__":
    from services.extractor.registry import main

    raise SystemExit(main())
