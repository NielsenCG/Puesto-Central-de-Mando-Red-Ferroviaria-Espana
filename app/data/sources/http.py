"""Cliente HTTP compartido por las fuentes, con métricas y manejo de errores homogéneo."""

from __future__ import annotations

import time
from typing import Any

import httpx

from app.monitoring.metrics import STATS


class SourceError(RuntimeError):
    pass


class JsonSource:
    name = "base"

    def __init__(self, base_url: str, timeout: float, user_agent: str, client: httpx.Client | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = client or httpx.Client(
            timeout=timeout, headers={"User-Agent": user_agent, "Accept": "application/json"}, follow_redirects=True
        )

    def get(self, path: str, params: dict[str, Any] | None = None, metric_name: str | None = None) -> Any:
        label = metric_name or f"{self.name}:{path.split('?')[0].strip('/')}"
        t0 = time.perf_counter()
        try:
            resp = self._client.get(f"{self.base_url}/{path.lstrip('/')}", params=params)
            resp.raise_for_status()
            data = resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            STATS.record_ingest(label, False, time.perf_counter() - t0, error=str(exc))
            raise SourceError(f"{label}: {exc}") from exc
        items = _count(data)
        STATS.record_ingest(label, True, time.perf_counter() - t0, items=items)
        return data

    def close(self) -> None:
        self._client.close()


def _count(data: Any) -> int:
    if isinstance(data, list):
        return len(data)
    if isinstance(data, dict):
        for key in ("trains", "incidents", "alerts", "warnings"):
            if isinstance(data.get(key), list):
                return len(data[key])
    return 1
