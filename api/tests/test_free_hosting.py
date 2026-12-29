"""Single-container free hosting helpers: embedded outbox worker and startup auto-seed."""

from __future__ import annotations

import threading
from collections.abc import Mapping
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient

from xmoney.config import get_settings
from xmoney.main import create_app


def test_single_container_flags_default_off() -> None:
    settings = get_settings()
    assert settings.embedded_outbox_worker is False
    assert settings.auto_seed_demo is False


def test_embedded_outbox_worker_starts_and_stops_with_lifespan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = threading.Event()
    stopped = threading.Event()

    def fake_run_forever(
        handlers: Mapping[str, Any], stop: threading.Event, *, poll_seconds: float | None = None
    ) -> None:
        started.set()
        stop.wait(timeout=5.0)
        stopped.set()

    monkeypatch.setenv("EMBEDDED_OUTBOX_WORKER", "true")
    get_settings.cache_clear()
    monkeypatch.setattr("xmoney.outbox.worker.default_handlers", lambda: {})
    monkeypatch.setattr("xmoney.outbox.worker.run_forever", fake_run_forever)
    try:
        with TestClient(create_app()) as client:
            assert started.wait(timeout=2.0)
            assert client.get("/health").status_code == 200
        assert stopped.wait(timeout=2.0)
    finally:
        get_settings.cache_clear()


def test_auto_seed_demo_runs_on_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[object] = []

    @contextmanager
    def fake_session() -> Any:
        yield "fake-session"

    def fake_seed(session: Any) -> bool:
        calls.append(session)
        return len(calls) == 1

    seeded_posts: list[object] = []

    def fake_insert(session: Any) -> None:
        seeded_posts.append(session)

    monkeypatch.setenv("AUTO_SEED_DEMO", "true")
    get_settings.cache_clear()
    monkeypatch.setattr("xmoney.db.get_sessionmaker", lambda: fake_session)
    monkeypatch.setattr("xmoney.demo.seed", fake_seed)
    monkeypatch.setattr("xmoney.social.seed.insert_seed_posts", fake_insert)
    try:
        with TestClient(create_app()):
            pass
        with TestClient(create_app()):
            pass
        assert calls == ["fake-session", "fake-session"]
        assert seeded_posts == ["fake-session", "fake-session"]
    finally:
        get_settings.cache_clear()
