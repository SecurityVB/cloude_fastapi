from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool
from sqlalchemy.engine import make_url

from src.config import DATABASE_URL
from src.database.database import Base
from src.users.schemas import User, Role, AuthSession
from src.catalogs.schemas import File
from src.sharing.schemas import Share


config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

url = make_url(DATABASE_URL)
url = url.set(drivername='postgresql+psycopg')

target_metadata = Base.metadata

def run_migrations_offline() -> None:
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={'paramstyle': 'named'},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(url, poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
