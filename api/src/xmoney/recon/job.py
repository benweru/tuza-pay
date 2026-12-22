"""Run one reconciliation pass. EventBridge starts this as an ECS task."""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence

from xmoney.db import get_sessionmaker, import_mapped_tables
from xmoney.payments.deps import build_rails
from xmoney.recon.service import run_recon

logger = logging.getLogger("xmoney.recon")


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="xmoney-recon", description=__doc__.splitlines()[0])
    parser.add_argument(
        "--ledger-only",
        action="store_true",
        help="skip the rail checks, for a demo whose in-memory mock forgets payments on restart",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    import_mapped_tables()
    rails = None if args.ledger_only else build_rails()
    try:
        with get_sessionmaker()() as session:
            report = run_recon(session, rails)
    finally:
        if rails is not None:
            rails.close()
    logger.info(
        "recon %s: %d classified break(s), %d unexplained",
        report.run_id,
        report.break_count,
        report.unexplained_count,
    )


if __name__ == "__main__":
    main()
