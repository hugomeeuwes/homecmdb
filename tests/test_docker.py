"""Tests for Docker and Portainer connections (containers as CIs)."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.homecmdb.adapters.docker import (
    endpoint_address,
    parse_containers,
    split_image,
)
from custom_components.homecmdb.const import DOMAIN

DOCKER_URL = "http://192.168.100.5:2375"
DOCKER = {"id": "dk1", "adapter": "docker", "url": "192.168.100.5:2375"}
PORTAINER_URL = "https://192.168.100.9:9443"
PORTAINER = {
    "id": "pt1",
    "adapter": "portainer",
    "url": "192.168.100.9:9443",
    "api_key": "ptr_x",
}

CONTAINERS = [
    {
        "Names": ["/immich_server"],
        "Image": "ghcr.io/immich-app/immich-server:v1.120.0",
        "State": "running",
        "Ports": [
            {"PrivatePort": 2283, "PublicPort": 2283, "Type": "tcp"},
            {"PrivatePort": 2283, "PublicPort": 2283, "Type": "tcp", "IP": "::"},
        ],
        "Labels": {"com.docker.compose.project": "immich"},
        "NetworkSettings": {
            "Networks": {"immich_default": {"IPAddress": "172.18.0.3"}}
        },
        "HostConfig": {"NetworkMode": "immich_default"},
    },
    {
        "Names": ["/immich_postgres"],
        "Image": "tensorchord/pgvecto-rs:pg14-v0.2.0@sha256:abc",
        "State": "running",
        "Ports": [],
        "Labels": {"com.docker.compose.project": "immich"},
    },
    {
        "Names": ["/adguard"],
        "Image": "adguard/adguardhome:latest",
        "State": "exited",
        "Labels": {"org.opencontainers.image.version": "v0.107.55"},
        # macvlan: its own MAC on the LAN.
        "NetworkSettings": {
            "Networks": {
                "lan": {"IPAddress": "192.168.1.53", "MacAddress": "02:42:C0:A8:01:35"}
            }
        },
    },
]


def test_parse_containers() -> None:
    """Names, image, version, ports, project and own MACs."""
    items = {c.name: c for c in parse_containers(CONTAINERS, "local")}
    immich = items["immich_server"]
    assert immich.image == "ghcr.io/immich-app/immich-server"
    assert immich.version == "v1.120.0" and immich.ports == [2283]
    assert immich.project == "immich" and immich.running
    assert items["immich_postgres"].tag == "pg14-v0.2.0"
    adguard = items["adguard"]
    assert adguard.version == "v0.107.55" and adguard.running is False
    assert adguard.macs == ["02:42:c0:a8:01:35"]
    assert split_image("localhost:5000/app") == ("localhost:5000/app", None)
    assert split_image("sha256:abc") == (None, None)
    assert endpoint_address("unix:///var/run/docker.sock", "p") == "p"
    assert endpoint_address("tcp://10.0.0.5:2375", None) == "10.0.0.5"
    assert endpoint_address("10.0.0.6:9001", None) == "10.0.0.6"


def _mock_docker(aioclient_mock: AiohttpClientMocker, writable: bool = False) -> None:
    aioclient_mock.get(
        f"{DOCKER_URL}/info",
        json={"Name": "omv", "OperatingSystem": "Debian GNU/Linux 12"},
    )
    aioclient_mock.get(f"{DOCKER_URL}/version", json={"Version": "27.3.1"})
    aioclient_mock.get(f"{DOCKER_URL}/containers/json?all=1", json=CONTAINERS)
    aioclient_mock.post(
        f"{DOCKER_URL}/containers/homecmdb-write-probe-does-not-exist/start",
        status=404 if writable else 403,
    )


async def test_docker_containers(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Containers run on the engine, which runs on the machine; apps by port."""
    reg = dr.async_get(hass)
    omv_src = MockConfigEntry(domain="openmediavault")
    omv_src.add_to_hass(hass)
    omv = reg.async_get_or_create(
        config_entry_id=omv_src.entry_id,
        identifiers={("openmediavault", "omv")},
        name="OMV",
        configuration_url="http://192.168.100.5",
    )
    immich_src = MockConfigEntry(domain="immich")
    immich_src.add_to_hass(hass)
    immich = reg.async_get_or_create(
        config_entry_id=immich_src.entry_id,
        identifiers={("immich", "im")},
        name="Immich",
        configuration_url="http://192.168.100.5:2283",
    )
    _mock_docker(aioclient_mock)
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": [DOCKER]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    inv = entry.runtime_data
    by_name = {c.name: c for c in inv.cis.values()}
    rels = {(r.from_ci, r.type, r.to_ci) for r in inv.relationships}
    machine = next(c for c in inv.cis.values() if c.ha_device_id == omv.id)
    engine = by_name["Docker (omv)"]
    assert engine.firmware == "27.3.1" and engine.container["os"].startswith("Debian")
    assert (engine.ci_id, "runs_on", machine.ci_id) in rels
    server = by_name["immich_server"]
    assert server.ci_class == "container" and server.firmware == "v1.120.0"
    assert server.model == "ghcr.io/immich-app/immich-server"
    assert server.container["ports"] == [2283] and server.online is True
    assert (server.ci_id, "runs_on", engine.ci_id) in rels
    stack = next(
        c
        for c in inv.cis.values()
        if c.name == "immich" and c.ci_class == "application"
    )
    assert (server.ci_id, "part_of", stack.ci_id) in rels
    assert (by_name["immich_postgres"].ci_id, "part_of", stack.ci_id) in rels
    assert stack.online is True
    assert by_name["adguard"].online is False
    assert by_name["adguard"].run_state == "exited"
    assert server.run_state == "running"
    app = next(c for c in inv.cis.values() if c.ha_device_id == immich.id)
    assert (app.ci_id, "runs_on", server.ci_id) in rels
    assert inv.connections["dk1"].data.excess_privileges == []


async def test_docker_write_access_reported(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """An API that allows writes counts as excess privileges."""
    from custom_components.homecmdb.connections import create_connection_adapter

    _mock_docker(aioclient_mock, writable=True)
    data = await create_connection_adapter(hass, DOCKER).async_get_data()
    assert data.excess_privileges == ["Docker API: write access (start/stop/create)"]


async def test_portainer_environments(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Every Docker environment of Portainer; admin tokens are reported."""
    aioclient_mock.get(f"{PORTAINER_URL}/api/status", json={"Version": "2.24.0"})
    aioclient_mock.get(
        f"{PORTAINER_URL}/api/endpoints",
        json=[
            {
                "Id": 1,
                "Name": "local",
                "Type": 1,
                "URL": "unix:///var/run/docker.sock",
                "Status": 1,
            },
            {
                "Id": 3,
                "Name": "nas",
                "Type": 2,
                "URL": "192.168.100.5:9001",
                "Status": 1,
            },
            {"Id": 4, "Name": "k8s", "Type": 5, "URL": "x", "Status": 1},
        ],
    )
    for ep, name, rows in ((1, "portainer-host", []), (3, "omv", CONTAINERS[:1])):
        base = f"{PORTAINER_URL}/api/endpoints/{ep}/docker"
        aioclient_mock.get(
            f"{base}/info", json={"Name": name, "ServerVersion": "27.3.1"}
        )
        aioclient_mock.get(f"{base}/containers/json?all=1", json=rows)
    aioclient_mock.get(f"{PORTAINER_URL}/api/users/me", json={"Role": 1})
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": [PORTAINER]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    inv = entry.runtime_data
    by_name = {c.name: c for c in inv.cis.values()}
    rels = {(r.from_ci, r.type, r.to_ci) for r in inv.relationships}
    portainer = next(
        c
        for c in inv.cis.values()
        if c.ci_class == "application" and c.name == "Portainer"
    )
    assert portainer.firmware == "2.24.0"
    local = by_name["Docker (portainer-host)"]
    nas = by_name["Docker (omv)"]
    # The socket environment is the Portainer machine; the agent its own.
    machine_local = next(t for f, t_, t in rels if f == local.ci_id and t_ == "runs_on")
    machine_nas = next(t for f, t_, t in rels if f == nas.ci_id and t_ == "runs_on")
    assert "192.168.100.9" in inv.cis[machine_local].ip_addresses
    assert inv.cis[machine_nas].ip_addresses == ["192.168.100.5"]
    assert (by_name["immich_server"].ci_id, "runs_on", nas.ci_id) in rels
    assert (portainer.ci_id, "runs_on", machine_local) in rels
    data = inv.connections["pt1"].data
    assert data.excess_privileges == ["Portainer: administrator account"]
