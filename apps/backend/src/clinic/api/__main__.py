"""`uv run clinic-api`: serve the staff API on localhost only (the dashboard proxies to it).

Moved to `clinic.entrypoints.api` (backend LLD 6.8, 6.10); this module keeps the Phase 1 command and imports.
"""

from clinic.entrypoints.api import main, serve_options
from clinic.entrypoints.startup import HOST, KEEP_ALIVE_SECONDS

__all__ = ["HOST", "KEEP_ALIVE_SECONDS", "main", "serve_options"]

if __name__ == "__main__":
    main()
