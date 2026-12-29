"""HTTP application. Sandbox mode is checked before the process serves traffic."""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import uvicorn
from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.responses import Response

from xmoney import __version__
from xmoney.auth.routes import router as auth_router
from xmoney.config import get_settings
from xmoney.console.routes import router as console_router
from xmoney.errors import RateLimited, XMoneyError
from xmoney.history.routes import router as history_router
from xmoney.identity.routes import router as identity_router
from xmoney.inbox.routes import router as inbox_router
from xmoney.ledger.routes import router as ledger_router
from xmoney.payments.daraja_mock import DarajaMockState, build_daraja_router
from xmoney.payments.mock_store import MockPaymentStore
from xmoney.payments.routes import router as payments_router
from xmoney.payouts.routes import router as payouts_router
from xmoney.ratelimit.deps import limit_by_ip
from xmoney.ratelimit.service import EVERY_REQUEST
from xmoney.social.routes import router as social_router
from xmoney.tips.routes import router as tips_router
from xmoney.transfers.routes import router as transfers_router

logger = logging.getLogger("xmoney")

_NOTICE = (
    "Sandbox prototype. Not a Central Bank of Kenya licensed payment service. "
    "Not affiliated with X Corp. This process cannot move real money."
)


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logger.warning("Tuza is running in SANDBOX mode. It cannot move real money.")
    from xmoney.db import get_sessionmaker
    from xmoney.social.seed import insert_seed_posts

    # The feed used to be a static list, so the compose demo showed posts without seeding wallets.
    with get_sessionmaker()() as session:
        insert_seed_posts(session)
    if settings.auto_seed_demo:
        from xmoney.demo import seed

        with get_sessionmaker()() as session:
            added = seed(session)
        logger.info(
            "auto-seed: %s", "seeded demo wallets" if added else "demo wallets already exist"
        )
    stop_worker: threading.Event | None = None
    worker_thread: threading.Thread | None = None
    if settings.embedded_outbox_worker:
        from xmoney.outbox.worker import default_handlers, run_forever

        stop_worker = threading.Event()
        handlers = default_handlers()
        worker_thread = threading.Thread(
            target=run_forever,
            args=(handlers, stop_worker),
            name="xmoney-outbox-worker",
            daemon=True,
        )
        worker_thread.start()
        logger.info("embedded outbox worker started")
    try:
        yield
    finally:
        if stop_worker is not None:
            stop_worker.set()
        if worker_thread is not None:
            worker_thread.join(timeout=5.0)
            logger.info("embedded outbox worker stopped")


def _mock_session() -> Session:
    from xmoney.db import get_sessionmaker

    return get_sessionmaker()()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Tuza",
        version=__version__,
        summary="Sandbox-only pay-by-@handle wallet.",
        description=(
            "Sandbox-only prototype of a pay-by-@handle wallet for Kenya.\n\n"
            "This process refuses to run unless sandbox mode is on. It is not a "
            "Central Bank of Kenya licensed payment service, it is not affiliated "
            "with X Corp., and it cannot move real money."
        ),
        lifespan=_lifespan,
    )
    app.state.daraja = DarajaMockState(store=MockPaymentStore(_mock_session))

    @app.middleware("http")
    async def mark_sandbox(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        response.headers["X-Sandbox"] = "true"
        response.headers["X-Moves-Real-Money"] = "false"
        return response

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE"],
            allow_headers=["Content-Type", "Idempotency-Key"],
        )

    @app.exception_handler(XMoneyError)
    def handle_domain_error(_request: Request, exc: XMoneyError) -> JSONResponse:
        headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, RateLimited) else None
        return JSONResponse(
            status_code=exc.http_status,
            content={"error": exc.code, "message": str(exc)},
            headers=headers,
        )

    @app.get("/", tags=["meta"])
    def root() -> dict[str, object]:
        return {
            "service": "Tuza",
            "version": __version__,
            "mode": "sandbox",
            "moves_real_money": False,
            "docs": "/docs",
            "notice": _NOTICE,
        }

    @app.get("/health", tags=["meta"])
    def health() -> dict[str, object]:
        return {
            "status": "ok",
            "service": "xmoney-kenya",
            "mode": "sandbox",
            "moves_real_money": False,
        }

    every_request = [Depends(limit_by_ip(EVERY_REQUEST))]
    for router in (
        identity_router,
        auth_router,
        console_router,
        inbox_router,
        payments_router,
        payouts_router,
        transfers_router,
        tips_router,
        social_router,
        history_router,
        ledger_router,
    ):
        app.include_router(router, prefix="/v1", dependencies=every_request)
    app.include_router(build_daraja_router(), prefix="/sandbox/daraja", dependencies=every_request)
    return app


app = create_app()


def main() -> None:
    uvicorn.run("xmoney.main:app", host="0.0.0.0", port=8000)
