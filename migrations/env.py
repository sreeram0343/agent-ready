"""Read connection settings at runtime, never from alembic.ini."""

from alembic import context

from agentready.core.config import get_settings
from agentready.storage import database, metadata

engine = database(get_settings())
try:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata)
        with context.begin_transaction():
            context.run_migrations()
finally:
    engine.dispose()
