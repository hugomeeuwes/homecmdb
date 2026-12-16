"""Tests for newer Docker images and end of support (outdated.py)."""

import re

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.homecmdb.models import ConfigurationItem
from custom_components.homecmdb.outdated import (
    OutdatedChecker,
    RegistryClient,
    image_reference,
    match_release,
    pick_platform,
    product_candidates,
)

HUB = "https://registry-1.docker.io/v2/library/nginx/manifests"


def _ci(**kw) -> ConfigurationItem:
    return ConfigurationItem(
        ci_id=kw.pop("ci_id", "c"),
        name=kw.pop("name", "x"),
        ci_class="container",
        first_seen="x",
        **kw,
    )


def test_image_reference() -> None:
    """Docker Hub short names, other registries, pinned images."""
    assert image_reference("nginx") == (
        "registry-1.docker.io",
        "library/nginx",
        "latest",
    )
    assert image_reference("nginx:1.27") == (
        "registry-1.docker.io",
        "library/nginx",
        "1.27",
    )
    assert image_reference("linuxserver/plex:latest")[1] == "linuxserver/plex"
    assert image_reference("ghcr.io/immich-app/immich-server:release") == (
        "ghcr.io",
        "immich-app/immich-server",
        "release",
    )
    assert image_reference("localhost:5000/app:1")[0] == "localhost:5000"
    assert image_reference("nginx@sha256:abc") is None
    assert image_reference("sha256:abc") is None


def test_platform_and_release() -> None:
    """Platform choice in an index; longest matching release cycle."""
    index = {
        "manifests": [
            {"digest": "a", "platform": {"os": "linux", "architecture": "amd64"}},
            {
                "digest": "b",
                "platform": {"os": "linux", "architecture": "arm", "variant": "v7"},
            },
            {
                "digest": "c",
                "platform": {"os": "linux", "architecture": "arm64", "variant": "v8"},
            },
        ]
    }
    assert pick_platform(index, "linux/amd64") == "a"
    assert pick_platform(index, "linux/arm/v7") == "b"
    assert pick_platform(index, "linux/arm64") == "c"
    assert pick_platform(index, "linux/s390x") is None
    releases = [{"name": "8"}, {"name": "8.4"}, {"name": "18"}]
    assert match_release(releases, "8.4.1")["name"] == "8.4"
    assert match_release(releases, "8.2")["name"] == "8"
    assert match_release(releases, "1.8") is None


def test_product_candidates() -> None:
    """Image names, aliases and suffixes; models."""
    db = _ci(container={"image": "postgres", "tag": "16"})
    assert product_candidates(db)[0] == "postgresql"
    app = _ci(container={"image": "ghcr.io/immich-app/immich-server"})
    assert "immich" in product_candidates(app)
    node = ConfigurationItem(
        ci_id="n", name="pve", ci_class="hypervisor", first_seen="x", model="Proxmox VE"
    )
    assert product_candidates(node)[0] == "proxmox-ve"


async def test_registry_digests(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Anonymous token, then index -> platform manifest -> config."""
    calls = {"n": 0}

    async def head(method, url, data):
        calls["n"] += 1
        if calls["n"] == 1:
            return AiohttpClientMockResponse(
                method,
                url,
                status=401,
                headers={
                    "WWW-Authenticate": 'Bearer realm="https://auth.docker.io/token",service="registry.docker.io",scope="repository:library/nginx:pull"'
                },
            )
        return AiohttpClientMockResponse(
            method, url, headers={"Docker-Content-Digest": "sha256:index"}
        )

    aioclient_mock.get(
        re.compile(r"https://auth\.docker\.io/token.*"), json={"token": "t"}
    )
    aioclient_mock.head(f"{HUB}/1.27", side_effect=head)
    aioclient_mock.get(
        f"{HUB}/1.27",
        json={
            "manifests": [
                {
                    "digest": "sha256:amd",
                    "platform": {"os": "linux", "architecture": "amd64"},
                }
            ]
        },
        headers={"Docker-Content-Digest": "sha256:index"},
    )
    aioclient_mock.get(
        f"{HUB}/sha256:amd", json={"config": {"digest": "sha256:config"}}
    )
    client = RegistryClient(async_get_clientsession(hass))
    reg, repo, tag = image_reference("nginx:1.27")
    assert await client.tag_digest(reg, repo, tag) == "sha256:index"
    assert await client.platform_digests(reg, repo, tag, "linux/amd64") == {
        "sha256:index",
        "sha256:amd",
        "sha256:config",
    }


async def test_apply(hass: HomeAssistant, aioclient_mock: AiohttpClientMocker) -> None:
    """Outdated image -> pending update; support date fills end of life."""

    class Inv:
        cis: dict | None = None

        def async_connection_updated(self):
            pass

    inv = Inv()
    old = _ci(
        ci_id="old",
        container={
            "image": "nginx",
            "tag": "1.27",
            "image_ref": "nginx:1.27",
            "image_id": "sha256:old",
            "platform": "linux/amd64",
        },
        firmware="1.27",
    )
    new = _ci(
        ci_id="new",
        container={
            "image": "nginx",
            "tag": "1.27",
            "image_ref": "nginx:1.27",
            "image_id": "sha256:config",
            "platform": "linux/amd64",
        },
    )
    manual = _ci(
        ci_id="man",
        container={"image": "nginx", "tag": "1.27"},
        firmware="1.27.3",
        end_of_life="2030-01-01",
        sources={"end_of_life": "manual"},
    )
    inv.cis = {c.ci_id: c for c in (old, new, manual)}
    aioclient_mock.head(
        f"{HUB}/1.27", headers={"Docker-Content-Digest": "sha256:index"}
    )
    aioclient_mock.get(
        f"{HUB}/1.27",
        json={"config": {"digest": "sha256:config"}},
        headers={"Docker-Content-Digest": "sha256:index"},
    )
    aioclient_mock.get(
        "https://endoflife.date/api/v1/products",
        json={"result": [{"name": "nginx"}, {"name": "postgresql"}]},
    )
    aioclient_mock.get(
        "https://endoflife.date/api/v1/products/nginx",
        json={
            "result": {
                "releases": [
                    {
                        "name": "1.27",
                        "eolFrom": "2025-04-15",
                        "isEol": True,
                        "latest": {"name": "1.27.5"},
                    }
                ]
            }
        },
    )
    checker = OutdatedChecker(hass, inv, images=True, eol=True)
    await checker.async_check()
    checker.async_apply(inv.cis)
    assert [u["source"] for u in old.pending_updates] == ["image"]
    assert new.pending_updates == []
    assert (
        old.end_of_life == "2025-04-15"
        and old.sources["end_of_life"] == "endoflife.date"
    )
    assert old.support["latest"] == "1.27.5" and old.support["is_eol"]
    assert manual.end_of_life == "2030-01-01"
    # The tag did not move: no second manifest download.
    gets = sum(
        1
        for c in aioclient_mock.mock_calls
        if c[0] == "GET" and "registry" in str(c[1])
    )
    await checker.async_check()
    assert (
        sum(
            1
            for c in aioclient_mock.mock_calls
            if c[0] == "GET" and "registry" in str(c[1])
        )
        == gets
    )


async def test_module_setup(hass: HomeAssistant) -> None:
    """The modules switch the checker on; unloading stops its timers."""
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.homecmdb.const import DOMAIN

    entry = MockConfigEntry(
        domain=DOMAIN, options={"image_updates_enabled": True, "eol_enabled": True}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.outdated is not None
    assert await hass.config_entries.async_unload(entry.entry_id)
