"""Container state from the Docker Engine API, over the local Unix socket."""

from __future__ import annotations

import json
from typing import Any

import httpx

from triage.backends import BackendError
from triage.services import HIDDEN


class Docker:
    def __init__(self, socket_path: str, network: str, client: httpx.Client | None = None,
                 timeout_s: float = 10.0):
        self.network = network
        self.client = client or httpx.Client(
            transport=httpx.HTTPTransport(uds=socket_path),
            base_url="http://docker",
            timeout=timeout_s,
        )

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        try:
            response = self.client.get(path, params=params)
        except httpx.HTTPError as exc:
            raise BackendError(f"Docker API unreachable: {exc.__class__.__name__}") from exc
        if response.status_code != 200:
            raise BackendError(f"Docker API returned HTTP {response.status_code}")
        return response.json()

    def _containers(self) -> list[dict[str, Any]]:
        filters = json.dumps({"network": [self.network]})
        return self._get("/containers/json", {"all": "true", "filters": filters})

    def status(self) -> dict[str, Any]:
        """State, restarts, health and OOM kills for every visible container on the demo network."""
        rows = []
        for container in self._containers():
            name = (container.get("Names") or ["/?"])[0].lstrip("/")
            if name in HIDDEN:
                continue
            detail = self._get(f"/containers/{container['Id']}/json")
            state = detail.get("State") or {}
            rows.append(
                {
                    "container": name,
                    "state": state.get("Status", container.get("State")),
                    "status": container.get("Status", ""),
                    "restarts": detail.get("RestartCount", 0),
                    "health": (state.get("Health") or {}).get("Status", "none"),
                    "oom_killed": bool(state.get("OOMKilled")),
                    "exit_code": state.get("ExitCode", 0),
                }
            )
        rows.sort(key=lambda r: (r["state"] == "running", r["health"] != "unhealthy", r["container"]))
        return {"containers": rows}

    def published_url(self, container_name: str, private_port: int) -> str | None:
        """http://localhost:<host port> for a container port Docker published to a random port."""
        for container in self._containers():
            if f"/{container_name}" not in (container.get("Names") or []):
                continue
            for port in container.get("Ports") or []:
                if port.get("PrivatePort") == private_port and port.get("PublicPort"):
                    return f"http://localhost:{port['PublicPort']}"
        return None
