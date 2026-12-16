from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from mock_apis import seed
from mock_apis.chaos import ChaosConfig
from mock_apis.main import create_app
from mock_apis.store import Store


@pytest.fixture(scope="session")
def seed_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("seed")
    seed.write(out)
    return out


@pytest.fixture
def store(seed_dir: Path) -> Store:
    return Store(seed_dir, now=datetime.now(UTC).replace(microsecond=0))


@pytest.fixture
def chaos() -> ChaosConfig:
    return ChaosConfig()


@pytest.fixture
async def mock_api(store: Store, chaos: ChaosConfig) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(store=store, chaos=chaos)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://mock") as client:
        yield client
