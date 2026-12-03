"""Lambda entrypoint for the public demo.

The function is not in a VPC, so it can call the RDS API. Postgres stays stopped
until a request arrives. The first request starts it and answers 503. Later
requests run the FastAPI app. A second event, ``{"task": "outbox"}``, runs one
outbox poll. ``{"task": "idle"}`` stops the database after a quiet period.

Local ``make demo`` does not use this module. ``DB_IDENTIFIER`` unset means
"database is already up" (tests).
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

_READY = "available"
_STOPPED = "stopped"
_cache_until = 0.0
_cached_status = ""
_app_ready = False
_migrated = False


def handler(event: dict[str, Any], context: object) -> dict[str, Any]:
    task = event.get("task")
    if task == "idle":
        return _idle()
    if task == "outbox":
        return _outbox()
    status = _status()
    if status != _READY:
        if status == _STOPPED:
            _start()
            _enable_worker(True)
        return _waking(status)
    _enable_worker(True)
    _touch()
    return _http(event, context)


def _status() -> str:
    global _cache_until, _cached_status
    identifier = os.environ.get("DB_IDENTIFIER", "")
    if not identifier:
        return _READY
    now = time.monotonic()
    if now < _cache_until and _cached_status:
        return _cached_status
    import boto3  # type: ignore[import-not-found]

    described = boto3.client("rds").describe_db_instances(DBInstanceIdentifier=identifier)
    status = str(described["DBInstances"][0]["DBInstanceStatus"])
    _cached_status = status
    _cache_until = now + 15
    return status


def _start() -> None:
    import boto3

    boto3.client("rds").start_db_instance(DBInstanceIdentifier=os.environ["DB_IDENTIFIER"])


def _stop() -> None:
    import boto3

    boto3.client("rds").stop_db_instance(DBInstanceIdentifier=os.environ["DB_IDENTIFIER"])


def _touch() -> None:
    name = os.environ.get("IDLE_PARAMETER", "")
    if not name:
        return
    import boto3

    boto3.client("ssm").put_parameter(
        Name=name,
        Value=str(int(time.time())),
        Type="String",
        Overwrite=True,
    )


def _idle() -> dict[str, Any]:
    """Stop Postgres when the last real request is older than the idle window."""
    if not os.environ.get("DB_IDENTIFIER"):
        return {"stopped": False}
    if _status() != _READY:
        return {"stopped": False}
    name = os.environ.get("IDLE_PARAMETER", "")
    idle_seconds = int(os.environ.get("IDLE_SECONDS", "7200"))
    last = 0
    if name:
        import boto3

        try:
            last = int(boto3.client("ssm").get_parameter(Name=name)["Parameter"]["Value"])
        except Exception:
            last = 0
    if last and time.time() - last < idle_seconds:
        return {"stopped": False}
    _stop()
    _enable_worker(False)
    return {"stopped": True}


def _enable_worker(enabled: bool) -> None:
    rule = os.environ.get("WORKER_RULE", "")
    if not rule:
        return
    import boto3

    events = boto3.client("events")
    if enabled:
        events.enable_rule(Name=rule)
    else:
        events.disable_rule(Name=rule)


def _outbox() -> dict[str, Any]:
    if _status() != _READY:
        return {"ran": False}
    _load_db_env()
    _migrate()
    from xmoney.db import get_sessionmaker
    from xmoney.outbox.worker import default_handlers, run_one

    with get_sessionmaker()() as session:
        outcome = run_one(session, default_handlers())
    return {"ran": True, "outcome": outcome.value}


def _waking(status: str) -> dict[str, Any]:
    body = {
        "error": "waking",
        "message": "The demo database is starting. Try again in a few minutes.",
        "db_status": status,
    }
    return {
        "statusCode": 503,
        "headers": {
            "content-type": "application/json",
            "retry-after": "60",
            "x-sandbox": "true",
            "x-moves-real-money": "false",
        },
        "body": json.dumps(body),
    }


def _http(event: dict[str, Any], context: object) -> dict[str, Any]:
    expected = os.environ.get("ORIGIN_VERIFY", "")
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    if expected and headers.get("x-origin-verify") != expected:
        return {
            "statusCode": 403,
            "body": json.dumps({"error": "forbidden", "message": "Use the CloudFront URL."}),
        }
    _load_db_env()
    _migrate()
    from mangum import Mangum  # type: ignore[import-not-found]

    from xmoney.main import app

    result: dict[str, Any] = Mangum(app, lifespan="off")(event, context)
    return result


def _migrate() -> None:
    global _migrated
    if _migrated:
        return
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config("alembic.ini"), "head")
    _migrated = True


def _load_db_env() -> None:
    global _app_ready
    if _app_ready or os.environ.get("DATABASE_URL"):
        _app_ready = True
        return
    public = os.environ.get("PUBLIC_URL_PARAMETER", "")
    if public and not os.environ.get("PUBLIC_BASE_URL"):
        import boto3

        param = boto3.client("ssm").get_parameter(Name=public)
        os.environ["PUBLIC_BASE_URL"] = param["Parameter"]["Value"]
    secret_id = os.environ.get("DB_SECRET_ARN", "")
    if not secret_id:
        _app_ready = True
        return
    import boto3

    raw = boto3.client("secretsmanager").get_secret_value(SecretId=secret_id)["SecretString"]
    parsed = json.loads(raw)
    os.environ["DB_USERNAME"] = parsed["username"]
    os.environ["DB_PASSWORD"] = parsed["password"]
    from xmoney.config import get_settings

    get_settings.cache_clear()
    _app_ready = True
