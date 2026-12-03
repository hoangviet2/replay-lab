from pathlib import Path
from typing import Any

import yaml

COMPOSE = Path(__file__).resolve().parent.parent / "docker-compose.yml"


def services() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(COMPOSE.read_text())
    return data["services"]  # type: ignore[no-any-return]


def test_exactly_three_services() -> None:
    assert set(services()) == {"caddy", "api", "postgres"}


def test_postgres_and_api_publish_no_ports() -> None:
    # Only caddy is public; api and postgres stay on the internal network.
    s = services()
    assert "ports" not in s["postgres"]
    assert "ports" not in s["api"]


def test_every_service_restarts_always() -> None:
    for name, service in services().items():
        assert service.get("restart") == "always", name
