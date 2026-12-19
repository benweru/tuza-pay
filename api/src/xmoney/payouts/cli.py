"""CLI for scheduled automatic creator tip payouts (`xmoney-tip-payouts sweep`)."""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence

from xmoney.db import get_sessionmaker, import_mapped_tables
from xmoney.payouts.service import sweep_batch

logger = logging.getLogger("xmoney.payouts")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="xmoney-tip-payouts",
        description=__doc__.splitlines()[0],
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("sweep", help="group queued batch tip payouts and enqueue outbox jobs")

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    import_mapped_tables()

    if args.command == "sweep":
        with get_sessionmaker()() as session:
            count = sweep_batch(session)
        logger.info("enqueued %d batch tip payout group(s)", count)


if __name__ == "__main__":
    main()
