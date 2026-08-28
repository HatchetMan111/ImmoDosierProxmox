"""Shared HTTP-Grundlage: Rate-Limiter, User-Agent, robots.txt-Befolgung."""
from __future__ import annotations

import logging
import threading
import time
from urllib import robotparser
from urllib.parse import urlsplit

import requests

from app import config

log = logging.getLogger("immoodossier.http")


class RateLimiter:
    """Globaler Mindestabstand zwischen Anfragen (thread-safe)."""

    def __init__(self, min_interval_seconds: float):
        self.min_interval = max(0.0, min_interval_seconds)
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                sleep_for = self._last + self.min_interval - now
                if sleep_for <= 0:
                    self._last = time.monotonic()
                    return
            time.sleep(min(sleep_for, 2.0))


GLOBAL_RATE_LIMITER = RateLimiter(config.REQUEST_INTERVAL_SECONDS)


class RobotsCache:
    """robots.txt pro Host einmal laden und cachen."""

    def __init__(self):
        self._cache: dict[str, robotparser.RobotFileParser | None] = {}
        self._lock = threading.Lock()

    def allowed(self, url: str) -> bool:
        if not config.RESPECT_ROBOTS_TXT:
            return True
        host = urlsplit(url).netloc
        with self._lock:
            if host not in self._cache:
                rp = robotparser.RobotFileParser()
                robots_url = f"{urlsplit(url).scheme}://{host}/robots.txt"
                try:
                    GLOBAL_RATE_LIMITER.wait()
                    resp = requests.get(
                        robots_url,
                        headers={"User-Agent": config.USER_AGENT},
                        timeout=config.HTTP_TIMEOUT,
                    )
                    if resp.status_code == 200:
                        rp.parse(resp.text.splitlines())
                    else:
                        # kein/ungültiges robots.txt -> nicht restriktiv
                        rp.parse([])
                except requests.RequestException as exc:
                    log.warning("robots.txt nicht ladbar (%s): %s", robots_url, exc)
                    rp.parse([])
                self._cache[host] = rp
            rp = self._cache[host]
        if rp is None:
            return True
        return rp.can_fetch(config.USER_AGENT, url)


ROBOTS = RobotsCache()


def http_get(url: str, extra_headers: dict | None = None) -> requests.Response:
    """Respektvoller GET: Rate-Limit, UA, robots.txt, klare Fehlerkette."""
    if not ROBOTS.allowed(url):
        raise PermissionError(f"robots.txt verbietet Abruf: {url}")
    headers = {"User-Agent": config.USER_AGENT}
    if extra_headers:
        headers.update(extra_headers)
    GLOBAL_RATE_LIMITER.wait()
    log.debug("GET %s", url)
    resp = requests.get(url, headers=headers, timeout=config.HTTP_TIMEOUT)
    resp.raise_for_status()
    return resp
