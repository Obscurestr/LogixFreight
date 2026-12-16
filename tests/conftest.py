from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from agent.config import Settings
from agent.tools import ToolContext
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


@pytest.fixture
def settings() -> Settings:
    from agent.config import Settings

    return Settings(_env_file=None, http_backoff_s=0.0, anthropic_api_key=None)  # type: ignore[call-arg]


@pytest.fixture
async def tool_ctx(store: Store, chaos: ChaosConfig, settings: Settings) -> AsyncIterator[ToolContext]:
    """ToolContext whose API client talks to the in-process mock API app."""
    from agent.clients.mock_api import MockApiClient
    from agent.memory import Conversation
    from agent.tools import ToolContext

    app = create_app(store=store, chaos=chaos)
    api = MockApiClient("http://mock", transport=httpx.ASGITransport(app=app), backoff_s=0.0)
    ctx = ToolContext(
        api=api, settings=settings, role="operator", conversation=Conversation("c1"), now=lambda: store.now
    )
    yield ctx
    await api.aclose()
