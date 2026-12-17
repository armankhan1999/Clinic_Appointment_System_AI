"""Every ORM model of the tenant schema, loaded.

A bounded context keeps its models in its own `infra/models.py` on the shared `Base`, and nothing imports
another context's models (data LLD 3.1). A foreign key names its table as text, so the table must be known
before a flush sorts the tables by their keys: `make_engine` loads them all for every process, and Alembic
and the schema tests read `metadata` here. The modules are found, not listed: a new context needs no entry.
"""

from functools import lru_cache
from importlib import import_module
from pathlib import Path

from sqlalchemy import MetaData

from clinic.db.models import Base


@lru_cache(maxsize=1)
def load_models() -> MetaData:
    for module in sorted(Path(__file__).resolve().parents[1].glob("*/infra/models.py")):
        import_module(f"clinic.{module.parts[-3]}.infra.models")
    return Base.metadata


metadata = load_models()
