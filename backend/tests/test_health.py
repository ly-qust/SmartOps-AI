from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy.exc import SQLAlchemyError

from app import database, main


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=main.app)
    async with httpx.AsyncClient(transport=transport, base_url="https://localhost") as http:
        yield http


@pytest.mark.anyio
async def test_live_does_not_require_storage(client, monkeypatch):
    monkeypatch.setattr(main, "check_ready", lambda: False)
    assert (await client.get("/health/live")).json() == {"status": "alive"}
    assert (await client.get("/health/ready")).status_code == 503


@pytest.mark.anyio
async def test_ready(client, monkeypatch):
    monkeypatch.setattr(main, "check_ready", lambda: True)
    result = await client.get("/health/ready")
    assert result.status_code == 200 and result.json() == {"status": "ready"}
    assert result.headers["cache-control"] == "no-store"


@pytest.mark.anyio
@pytest.mark.parametrize("error", [OSError, SQLAlchemyError, database.WrongInstance])
async def test_safe_failure(client, monkeypatch, caplog, error):
    monkeypatch.setattr(main, "check_ready", Mock(side_effect=error("sensitive detail")))
    result = await client.get("/health/ready")
    assert result.status_code == 503 and result.json() == {"status": "unavailable"}
    assert "sensitive detail" not in caplog.text


@pytest.mark.anyio
async def test_other_host_rejected(client):
    assert (await client.get("/health/live", headers={"host": "other.invalid"})).status_code == 400


def test_instance_mismatch(monkeypatch, tmp_path):
    monkeypatch.setattr(database, "DB_DIR", tmp_path)
    (tmp_path / "instance_id").write_text("a" * 64)
    connection = Mock()
    connection.execute.return_value.one.return_value = ("smartops_dev", "8.4.9", "b" * 64)
    with pytest.raises(database.WrongInstance):
        database.verify_instance(connection)
