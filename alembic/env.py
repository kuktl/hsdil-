from logging.config import fileConfig

from alembic import context
from app.database import engine
from app.models import Base

if context.config.config_file_name is not None:
    fileConfig(context.config.config_file_name)

target_metadata = Base.metadata


def only_our_tables(obj, name, type_, reflected, compare_to) -> bool:
    """Ignore tables the shared database holds that are not defined in app/models.py.

    Without this, autogenerate would emit DROP TABLE for them.
    """
    if type_ == "table" and reflected and compare_to is None:
        return False
    if type_ == "index" and reflected and compare_to is None:
        return obj.table.name in target_metadata.tables
    return True


def run_migrations_online() -> None:
    with engine.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, compare_type=True, include_object=only_our_tables
        )
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
