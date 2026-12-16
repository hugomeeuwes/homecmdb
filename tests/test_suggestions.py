"""Suggestions for Home Assistant integrations that support a device."""

from homeassistant.config_entries import ConfigFlow
from homeassistant.core import HomeAssistant
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    mock_config_flow,
    mock_integration,
    mock_platform,
)

from custom_components.homecmdb.models import ConfigurationItem, Interface
from custom_components.homecmdb.suggestions import (
    discovered_devices,
    find_suggestions,
)


def _ci(
    ci_id: str, mac: str, ip: str, host: str | None = None, **kw
) -> ConfigurationItem:
    return ConfigurationItem(
        ci_id=ci_id,
        name=ci_id,
        ci_class="unknown",
        first_seen="2026-01-01T00:00:00+00:00",
        interfaces=[Interface("mac", mac)],
        ip_addresses=[ip],
        hostname=host,
        present_in_ha=kw.pop("present_in_ha", False),
        **kw,
    )


def _find(hass, cis, discovered=(), matchers=()):
    return {
        (s["integration"], tuple(s["ci_ids"]), s.get("source"))
        for s in find_suggestions(
            hass,
            {c.ci_id: c for c in cis},
            router_adapter=None,
            connections=[],
            discovered=discovered,
            dhcp_matchers=matchers,
        )
        if s["target"] == "ha_integration"
    }


async def test_ha_integration_suggestions(hass: HomeAssistant) -> None:
    """Discovered devices and DHCP matchers lead to a suggestion."""
    plug = _ci("plug", "AA:BB:CC:00:00:01", "192.168.1.20", "kp115")
    tv = _ci("tv", "11:22:33:00:00:02", "192.168.1.21", "living-tv")
    phone = _ci("phone", "de:ad:be:ef:00:03", "192.168.1.22", "phone")
    known = _ci(
        "known",
        "AA:BB:CC:00:00:04",
        "192.168.1.23",
        "kp115-2",
        present_in_ha=True,
        integrations=["tuya"],
    )
    tracked = _ci(
        "tracked",
        "AA:BB:CC:00:00:05",
        "192.168.1.24",
        "kp303",
        present_in_ha=True,
        integrations=["tplink_deco"],
    )
    matchers = [
        {"domain": "tplink", "hostname": "k[lps]*", "macaddress": "AABBCC*"},
        {"domain": "tplink", "registered_devices": True},  # never on its own
        {"domain": "phones"},  # nothing to match on
    ]
    discovered = [{"domain": "cast", "ip": "192.168.1.21", "mac": "", "hostname": ""}]
    found = _find(hass, [plug, tv, phone, known, tracked], discovered, matchers)
    assert found == {
        ("tplink", ("plug",), "dhcp"),
        ("tplink", ("tracked",), "dhcp"),  # only seen by a wifi tracker
        ("cast", ("tv",), "discovered"),
    }

    # Once the integration is set up, matchers stay quiet.
    entry = MockConfigEntry(domain="tplink")
    entry.add_to_hass(hass)
    found = _find(hass, [plug, tv], discovered, matchers)
    assert found == {("cast", ("tv",), "discovered")}

    # An IP shared by two items is no proof of which one HA found.
    twin = _ci("twin", "11:22:33:00:00:09", "192.168.1.21")
    assert _find(hass, [tv, twin], discovered) == set()
    # Matching on MAC wins over the IP.
    discovered = [
        {"domain": "cast", "ip": "192.168.1.21", "mac": "112233000009", "hostname": ""}
    ]
    assert _find(hass, [tv, twin], discovered) == {("cast", ("twin",), "discovered")}


async def test_discovered_devices(hass: HomeAssistant) -> None:
    """Flows HA discovered are read with their address."""
    mock_integration(hass, MockModule("testdev"))
    mock_platform(hass, "testdev.config_flow", None)

    class Flow(ConfigFlow):
        VERSION = 1

        async def async_step_dhcp(self, discovery_info):
            return await self.async_step_confirm()

        async def async_step_confirm(self, user_input=None):
            return self.async_show_form(step_id="confirm")

    with mock_config_flow("testdev", Flow):
        await hass.config_entries.flow.async_init(
            "testdev",
            context={"source": "dhcp"},
            data=DhcpServiceInfo(
                ip="192.168.1.40", hostname="dev", macaddress="aabbcc000040"
            ),
        )
        assert discovered_devices(hass) == [
            {
                "domain": "testdev",
                "ip": "192.168.1.40",
                "mac": "aabbcc000040",
                "hostname": "dev",
            }
        ]
