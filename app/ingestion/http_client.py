from __future__ import annotations

import logging
import time
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)


class RespectfulHttpClient:
    def __init__(self, source: dict) -> None:
        settings = get_settings()
        self.user_agent = source.get("user_agent") or settings.scraper_user_agent
        self.timeout = int(source.get("timeout_seconds") or settings.scraper_timeout_seconds)
        self.delay = max(0.2, float(source.get("delay_seconds", 1.0)))
        self.respect_robots = bool(source.get("respect_robots", True))
        self._last_request_at = 0.0
        self._robots: dict[str, RobotFileParser | None] = {}
        configured_headers = source.get("headers") if isinstance(source.get("headers"), dict) else {}
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/json,text/csv,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.6",
        }
        headers.update({str(key): str(value) for key, value in configured_headers.items()})
        self.client = httpx.Client(
            follow_redirects=True,
            timeout=self.timeout,
            headers=headers,
        )

    def close(self) -> None:
        self.client.close()

    def __enter__(self) -> "RespectfulHttpClient":
        return self

    def __exit__(self, *_args) -> None:
        self.close()

    def _robots_parser(self, url: str) -> RobotFileParser | None:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin in self._robots:
            return self._robots[origin]
        robots_url = f"{origin}/robots.txt"
        try:
            response = self.client.get(robots_url)
            if response.status_code >= 400:
                self._robots[origin] = None
                return None
            parser = RobotFileParser()
            parser.set_url(robots_url)
            parser.parse(response.text.splitlines())
            self._robots[origin] = parser
            return parser
        except httpx.HTTPError as exc:
            logger.warning("Impossible de lire %s: %s", robots_url, exc)
            self._robots[origin] = None
            return None

    def allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parser = self._robots_parser(url)
        return True if parser is None else parser.can_fetch(self.user_agent, url)

    def get(self, url: str, **kwargs) -> httpx.Response:
        if not self.allowed(url):
            raise PermissionError(f"Exploration interdite par robots.txt: {url}")
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self.delay:
            time.sleep(self.delay - elapsed)
        response = self.client.get(url, **kwargs)
        self._last_request_at = time.monotonic()
        response.raise_for_status()
        return response
