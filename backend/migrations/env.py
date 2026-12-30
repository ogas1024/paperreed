from __future__ import annotations

import os
from importlib import import_module
from importlib.util import find_spec
from logging.config import fileConfig
from pkgutil import iter_modules

from alembic import context
from sqlalchemy import engine_from_config, pool

from paperreed import modules
from paperreed.core.db import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)


def get_database_url() -> str:
    url = os.environ.get("DATABASE_MIGRATION_URL") or os.environ.get("DATABASE_URL")
    if url:
        return url
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        return configured
    return "postgresql+psycopg://paperreed_owner:paperreed_owner@localhost:5432/paperreed"


# Register every module's declarative tables without importing the API or worker.
for module in iter_modules(modules.__path__, prefix=f"{modules.__name__}."):
    if module.ispkg and find_spec(f"{module.name}.models") is not None:
        import_module(f"{module.name}.models")

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=get_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section, {})
    section["sqlalchemy.url"] = get_database_url()
    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
