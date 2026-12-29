from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from xmoney.auth import models as auth_models  # noqa: F401
from xmoney.config import get_settings
from xmoney.console import models as console_models  # noqa: F401
from xmoney.db import Base
from xmoney.identity import models as identity_models  # noqa: F401
from xmoney.inbox import models as inbox_models  # noqa: F401
from xmoney.ledger import models as ledger_models  # noqa: F401
from xmoney.outbox import models as outbox_models  # noqa: F401
from xmoney.payments import models as payments_models  # noqa: F401
from xmoney.payouts import models as payouts_models  # noqa: F401
from xmoney.ratelimit import models as ratelimit_models  # noqa: F401
from xmoney.recon import models as recon_models  # noqa: F401
from xmoney.reversals import models as reversals_models  # noqa: F401
from xmoney.social import models as social_models  # noqa: F401
from xmoney.suspense import models as suspense_models  # noqa: F401
from xmoney.tips import models as tips_models  # noqa: F401
from xmoney.transfers import models as transfers_models  # noqa: F401

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    return get_settings().sqlalchemy_url


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = config.get_section(config.config_ini_section) or {}
    section["sqlalchemy.url"] = _database_url()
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
