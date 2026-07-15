from logging.config import fileConfig

from sqlalchemy import create_engine, pool

from alembic import context

from config.settings import settings
from models.base import Base

# Import all models so Base.metadata is populated
import models.influencer_profile  # noqa: F401
import models.influencer_lookup_alias  # noqa: F401
import models.influencer_daily_lookup_result  # noqa: F401
import models.influencer_daily_snapshot  # noqa: F401
import models.influencer_scrape_attempt  # noqa: F401
import models.influencer_query_task  # noqa: F401
import models.douyin_profile_search_task  # noqa: F401

config = context.config
config.set_main_option("sqlalchemy.url", settings.database_url_sync)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(
        settings.database_url_sync,
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
