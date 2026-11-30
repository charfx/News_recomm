from logging.config import fileConfig
from sqlalchemy import engine_from_config, pool
from alembic import context

from Backend.app.DB import Base, DATABASE_URL
from Backend.app import Models  # noqa: F401  (enregistre les tables)

config = context.config
config.set_main_option("sqlalchemy.url", DATABASE_URL)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

# Tables gérées hors Models.py (ex: créées par import_behaviors.py)
IGNORED_TABLES = {"hist_impressions"}


def include_object(obj, name, type_, reflected, compare_to):
    """Alembic ne doit jamais toucher aux tables ignorées ni à leurs index."""
    if type_ == "table" and name in IGNORED_TABLES:
        return False
    if type_ == "index" and obj.table.name in IGNORED_TABLES:
        return False
    return True


def run_migrations_offline() -> None:
    """Génère le SQL sans se connecter à la base."""
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        include_object=include_object,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Se connecte à la base, compare et applique."""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()