from __future__ import annotations

from typing import Any

from .automations import AutomationService
from .channels import ChannelService
from .config import Config
from .db import Database
from .gateway_keys import GatewayKeyService
from .org import OrgService
from .providers import ProviderRouter
from .providers.mock import ScriptFn
from .runtime import Runtime
from .service import Service
from .topics import TopicService


class AppState:
    """Wires the database, provider router, service layer and runtime together."""

    def __init__(
        self,
        config: Config,
        mock_scripts: dict[str, ScriptFn] | None = None,
        transports: dict[str, Any] | None = None,
    ):
        self.config = config
        self.config.workspace.mkdir(parents=True, exist_ok=True)
        self.db = Database(config.db_path)
        self.router = ProviderRouter(config, mock_scripts, transports)
        self.service = Service(self.db, config, self.router)
        self.org = OrgService(self.db)
        self.topics = TopicService(self.db)
        self.gateway_keys = GatewayKeyService(self.db)
        self.automations = AutomationService(self.db)
        self.channels = ChannelService(self.db, retry_base_s=config.outbox_retry_base_s)
        self.runtime = Runtime(self.db, config, self.service, self.router, topics=self.topics, automations=self.automations, channels=self.channels)
        self._closed = False

    async def start(self) -> None:
        await self.runtime.start()

    async def stop(self, drain_s: float | None = None) -> None:
        if self._closed:
            return
        self._closed = True
        await self.runtime.stop(drain_s=drain_s)
        await self.router.aclose()
        self.db.close()

    def wake(self) -> None:
        self.runtime.wake()
