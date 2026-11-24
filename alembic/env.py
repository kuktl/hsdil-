"""Tells Alembic where the database is (from .env) and what the tables should look
like (from app/models.py)."""

from logging.config import fileConfig

from alembic import context

from app.database import engine
from app.models import Base

if context.config.config_file_name is not None:
    fileConfig(context.config.config_file_name)

target_metadata = Base.metadata


def only_our_tables(obj, name, type_, reflected, compare_to) -> bool:
    """The Supabase database also holds tables made by other tools (the team's WhatsApp
    profile import, Supabase's own). Without this, Alembic would see those tables
    aren't in models.py and write a migration that DELETES them. So Alembic only ever
    looks at tables defined in app/models.py."""
    if type_ == "table" and reflected and compare_to is None:
        return False  # in the database but not in models.py: not ours, leave it alone
    if type_ == "index" and reflected and compare_to is None:
        return obj.table.name in target_metadata.tables  # only our tables' indexes
    return True


def run_migrations_online() -> None:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True,
                          include_object=only_our_tables)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
