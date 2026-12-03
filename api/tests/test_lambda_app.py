"""The Lambda entrypoint answers 503 until Postgres is up. It does not call AWS."""

from xmoney.lambda_app import handler


def test_idle_check_does_nothing_without_a_database() -> None:
    assert handler({"task": "idle"}, None) == {"stopped": False}


def test_a_stopped_database_is_a_503() -> None:
    from xmoney.lambda_app import _waking

    response = _waking("stopped")
    assert response["statusCode"] == 503
    assert "starting" in response["body"]
