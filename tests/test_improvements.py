"""Tests for classification, clean-up, Thread, the card sensor and CVEs."""

from datetime import timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.homecmdb import cve as cve_mod
from custom_components.homecmdb.adapters import (
    NetworkClient,
    NetworkSnapshot,
    RouterInfo,
)
from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.guess import guess_class

# --- 1. Classification ------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({"hostname": "Johns-iPhone"}, ("client", "hostname")),
        ({"hostname": "Galaxy-S23"}, ("client", "hostname")),
        ({"hostname": "DESKTOP-AB12CD"}, ("client", "hostname")),
        ({"hostname": "Apple-Watch-van-Kim"}, ("client", "hostname")),
        ({"hostname": "ESP_3A1B2C"}, ("iot_device", "hostname")),
        ({"hostname": "GE Security_4A05"}, ("iot_device", "hostname")),
        ({"hostname": "LGwebOSTV"}, ("media_device", "hostname")),
        ({"hostname": "BRN3C2AF4"}, None),
        ({"vendor": "Espressif Inc."}, ("iot_device", "vendor")),
        ({"vendor": "Tuya Smart Inc."}, ("iot_device", "vendor")),
        ({"vendor": "Sonos, Inc."}, ("media_device", "vendor")),
        ({"vendor": "Raspberry Pi Trading Ltd"}, ("hardware", "vendor")),
        # Apple makes phones, laptops and TV boxes: no guess from the vendor.
        ({"vendor": "Apple, Inc.", "mac": "a4:83:e7:00:00:01"}, None),
        ({"mac": "da:a1:19:00:00:01"}, ("client", "random_mac")),
        ({}, None),
    ],
)
def test_guess_class(kwargs, expected) -> None:
    """Generic hints give a class and a reason."""
    guess = guess_class(**kwargs)
    assert (guess and (guess.ci_class, guess.reason)) == expected


async def _setup(hass: HomeAssistant, options=None) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, options=options or {})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _snapshot(*clients: NetworkClient) -> NetworkSnapshot:
    return NetworkSnapshot(
        router=RouterInfo(name="router"), clients={c.mac: c for c in clients}
    )


async def test_network_and_ha_devices_are_classified(hass: HomeAssistant) -> None:
    """Router-only devices and unclassified HA devices get a guessed class."""
    other = MockConfigEntry(domain="some_cloud")
    other.add_to_hass(hass)
    tv = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("x", "1")}, name="Woonkamer TV"
    )
    entry = await _setup(hass)
    manager = entry.runtime_data
    manager.async_set_network(
        _snapshot(
            NetworkClient(
                mac="00:11:22:00:00:01", vendor="Espressif Inc.", online=True
            ),
            NetworkClient(mac="da:00:00:00:00:02", online=True),
        )
    )
    by_mac = {
        i.address: c
        for c in manager.cis.values()
        for i in c.interfaces
        if i.kind == "mac"
    }
    assert by_mac["00:11:22:00:00:01"].ci_class == "iot_device"
    assert by_mac["00:11:22:00:00:01"].class_reason == "vendor"
    assert by_mac["da:00:00:00:00:02"].ci_class == "client"
    tv_ci = next(c for c in manager.cis.values() if c.ha_device_id == tv.id)
    assert (tv_ci.ci_class, tv_ci.class_reason) == ("media_device", "name")

    # A class set by hand wins and is no guess any more.
    ci_id = by_mac["00:11:22:00:00:01"].ci_id
    manager.async_set_override(ci_id, "ci_class", "hardware")
    assert manager.cis[ci_id].ci_class == "hardware"
    assert manager.cis[ci_id].class_reason is None


# --- 2. Clean-up ------------------------------------------------------------


async def test_stale_items_are_hidden_or_forgotten(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Items gone longer than the setting are hidden; forgetting spares edits."""
    entry = await _setup(hass, {"stale_days": 30})
    manager = entry.runtime_data
    old_mac, kept_mac = "d8:00:00:00:00:01", "d8:00:00:00:00:02"
    manager.async_set_network(
        _snapshot(
            NetworkClient(mac=old_mac, online=True, hostname="phone-a"),
            NetworkClient(mac=kept_mac, online=True, hostname="phone-b"),
        )
    )
    ids = {c.hostname: c.ci_id for c in manager.cis.values() if c.hostname}
    manager.async_set_override(ids["phone-b"], "area", "Zolder")

    freezer.tick(timedelta(days=31))
    manager.async_set_network(_snapshot())
    assert manager.cis[ids["phone-a"]].stale
    assert manager.cis[ids["phone-b"]].stale

    hass.config_entries.async_update_entry(
        entry, options={"stale_days": 30, "stale_action": "remove"}
    )
    await hass.async_block_till_done()
    manager = entry.runtime_data
    manager.async_set_network(_snapshot())
    assert ids["phone-a"] not in manager.cis  # forgotten
    assert manager.cis[ids["phone-b"]].stale  # has an edit: only hidden

    # Back on the network: no longer old.
    manager.async_set_network(
        _snapshot(NetworkClient(mac=kept_mac, online=True, hostname="phone-b"))
    )
    assert not manager.cis[ids["phone-b"]].stale


# --- 3. Thread / Matter -----------------------------------------------------


async def test_thread_devices_join_their_network(hass: HomeAssistant) -> None:
    """Matter-over-Thread devices hang off a Thread network CI and its border router."""
    matter = MockConfigEntry(domain="matter")
    matter.add_to_hass(hass)
    otbr = MockConfigEntry(domain="otbr")
    otbr.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    border = dev_reg.async_get_or_create(
        config_entry_id=otbr.entry_id, identifiers={("otbr", "br")}, name="OTBR"
    )
    sensor = dev_reg.async_get_or_create(
        config_entry_id=matter.entry_id, identifiers={("matter", "s")}, name="Sensor"
    )
    plug = dev_reg.async_get_or_create(
        config_entry_id=matter.entry_id, identifiers={("matter", "p")}, name="Plug"
    )
    name_entity = ent_reg.async_get_or_create(
        "sensor",
        "matter",
        "s-net",
        device_id=sensor.id,
        translation_key="thread_network_name",
    )
    ent_reg.async_get_or_create(
        "sensor", "matter", "p-rssi", device_id=plug.id, translation_key="wifi_rssi"
    )
    hass.states.async_set(name_entity.entity_id, "MyHome")
    entry = await _setup(hass)
    manager = entry.runtime_data

    def ci_of(device):
        return next(c for c in manager.cis.values() if c.ha_device_id == device.id)

    assert ci_of(sensor).transport == "thread"
    assert ci_of(plug).transport == "wifi"
    net = next(c for c in manager.cis.values() if c.name == "Thread: MyHome")
    rels = {(r.from_ci, r.to_ci) for r in manager.relationships}
    assert (ci_of(sensor).ci_id, net.ci_id) in rels
    assert (net.ci_id, ci_of(border).ci_id) in rels


# --- 5. Dashboard card sensor -----------------------------------------------


async def test_problem_sensor_lists_problems(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """The open problems sensor carries the list the card shows."""
    entry = await _setup(hass)
    manager = entry.runtime_data
    freezer.tick(timedelta(minutes=1))
    manager.async_set_network(
        _snapshot(NetworkClient(mac="00:11:22:00:00:09", online=True, hostname="x"))
    )
    freezer.tick(timedelta(minutes=6))
    manager.problems.async_evaluate()
    sensor = next(
        e.entity_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.translation_key == "open_problems"
    )
    await hass.async_block_till_done()
    state = hass.states.get(sensor)
    for _ in range(3):
        manager.problems.async_evaluate()
        await hass.async_block_till_done()
        state = hass.states.get(sensor)
    attrs = state.attributes
    # A new device is news, not a problem: counted apart.
    assert attrs["by_rule"] == {}
    assert attrs["new_devices"] == 1


# --- 6. CVE ------------------------------------------------------------------


def test_version_matching() -> None:
    """Exact versions and ranges from NVD match criteria."""
    exact = {"criteria": "cpe:2.3:o:acme:fw:1.2.3:*:*:*:*:*:*:*"}
    assert cve_mod.version_matches(exact, "1.2.3")
    assert not cve_mod.version_matches(exact, "1.2.4")
    rng = {
        "criteria": "cpe:2.3:o:acme:fw:*:*:*:*:*:*:*:*",
        "versionStartIncluding": "1.0",
        "versionEndExcluding": "1.10",
    }
    assert cve_mod.version_matches(rng, "1.9.5")
    assert not cve_mod.version_matches(rng, "1.10")
    assert cve_mod.normalize_version("V1.2.3 Build 220518") == "1.2.3"
    assert (
        cve_mod.cpe_base("cpe:2.3:h:acme:fw:1.0:*:*:*:*:*:*:*") == "cpe:2.3:h:acme:fw"
    )
    assert cve_mod.cpe_base("nonsense") is None


def test_cpe_picking() -> None:
    """Product search words and scoring are generic, not per brand."""
    assert cve_mod.vendor_name("Signify Netherlands B.V.") == "philips"
    assert cve_mod.vendor_name("TP-Link Systems Inc.") == "tp-link"
    assert cve_mod.vendor_name("B.V.") is None
    assert cve_mod.search_terms("Deciso B.V.", "OPNsense") == [
        "deciso opnsense",
        "opnsense",
    ]
    assert cve_mod.search_terms("OPNsense", "OPNsense") == ["opnsense"]
    assert cve_mod.search_terms("Acme", None) == []
    bases = {
        "cpe:2.3:o:tp-link:deco_m5_firmware": "TP-Link Deco M5 Firmware",
        "cpe:2.3:h:tp-link:deco_m5": "TP-Link Deco M5",
        "cpe:2.3:o:tp-link:deco_m4_firmware": "TP-Link Deco M4 Firmware",
    }
    chosen, cands = cve_mod.pick_cpe(bases, "TP-Link", "Deco M5")
    assert chosen == "cpe:2.3:o:tp-link:deco_m5_firmware" and cands == []
    # Maker unknown to the NVD, model is the product: still found.
    chosen, _ = cve_mod.pick_cpe(
        {"cpe:2.3:a:opnsense:opnsense": "OPNsense"}, "Deciso B.V.", "OPNsense"
    )
    assert chosen == "cpe:2.3:a:opnsense:opnsense"
    # Two products fit about as well: the user picks.
    chosen, cands = cve_mod.pick_cpe(
        {
            "cpe:2.3:o:acme:hub_firmware": "Acme Hub",
            "cpe:2.3:o:other:hub_firmware": "Other Hub",
        },
        "Unknown Maker",
        "Hub",
    )
    assert chosen is None and len(cands) == 2
    assert cve_mod.version_matches(
        {"criteria": "cpe:2.3:o:acme:fw:*:*:*:*:*:*:*:*"}, cve_mod.ALL_VERSIONS
    )
    assert not cve_mod.version_matches(
        {"criteria": "cpe:2.3:o:acme:fw:*:*:*:*:*:*:*:*", "versionEndExcluding": "2"},
        cve_mod.ALL_VERSIONS,
    )


async def test_cve_check(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, monkeypatch
) -> None:
    """Products are found, CVEs matched to the version and ranked."""
    monkeypatch.setattr(cve_mod, "DELAY_NO_KEY", 0)
    other = MockConfigEntry(domain="some_cloud")
    other.add_to_hass(hass)
    cam = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id,
        identifiers={("x", "cam")},
        name="Camera",
        manufacturer="Acme Technologies Co., Ltd.",
        model="Cam 1",
        sw_version="2.0.1",
    )
    # No firmware version: only CVEs for all versions count.
    dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id,
        identifiers={("x", "cam2")},
        name="Camera 2",
        manufacturer="Acme",
        model="Cam 1",
        connections={(dr.CONNECTION_NETWORK_MAC, "00:11:22:33:44:56")},
    )
    aioclient_mock.get(
        cve_mod.NVD_CPES,
        json={
            "products": [
                {"cpe": {"cpeName": "cpe:2.3:o:acme:cam_1_firmware:2.0:*:*:*:*:*:*:*"}},
                {"cpe": {"cpeName": "cpe:2.3:h:acme:cam_1:-:*:*:*:*:*:*:*"}},
                {"cpe": {"cpeName": "cpe:2.3:h:acme:cam_10:-:*:*:*:*:*:*:*"}},
            ]
        },
    )
    vuln = lambda cid, crit, extra, score: {
        "cve": {
            "id": cid,
            "descriptions": [{"lang": "en", "value": f"{cid} text"}],
            "metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": score}}]},
            "configurations": [
                {
                    "nodes": [
                        {"cpeMatch": [{"vulnerable": True, "criteria": crit, **extra}]}
                    ]
                }
            ],
        }
    }
    base = "cpe:2.3:o:acme:cam_1_firmware"
    aioclient_mock.get(
        cve_mod.NVD_CVES,
        json={
            "totalResults": 4,
            "vulnerabilities": [
                vuln(
                    "CVE-1",
                    f"{base}:*:*:*:*:*:*:*:*",
                    {"versionEndExcluding": "2.1"},
                    5.0,
                ),
                vuln("CVE-2", f"{base}:2.0.1:*:*:*:*:*:*:*", {}, 9.8),
                vuln("CVE-3", f"{base}:1.0:*:*:*:*:*:*:*", {}, 7.0),
                vuln("CVE-4", f"{base}:*:*:*:*:*:*:*:*", {}, 4.0),
            ],
        },
    )
    aioclient_mock.get(cve_mod.KEV_URL, json={"vulnerabilities": [{"cveID": "CVE-1"}]})
    aioclient_mock.get(
        cve_mod.EPSS_URL, json={"data": [{"cve": "CVE-2", "epss": "0.12"}]}
    )
    entry = await _setup(hass, {"cve_enabled": True})
    manager = entry.runtime_data
    await manager.cve.async_run()
    await hass.async_block_till_done()

    ci = next(c for c in manager.cis.values() if c.ha_device_id == cam.id)
    found = manager.cve.findings()[ci.ci_id]
    assert found["cpe"] == f"{base}:2.0.1"
    assert [c["id"] for c in found["cves"]] == ["CVE-1", "CVE-2", "CVE-4"]
    assert found["cves"][0]["kev"] and found["cves"][1]["epss"] == 0.12
    cam2 = next(c for c in manager.cis.values() if c.name == "Camera 2")
    found2 = manager.cve.findings()[cam2.ci_id]
    assert found2["all_versions_only"] and found2["cpe"] == base
    assert [c["id"] for c in found2["cves"]] == ["CVE-4"]
    item = manager.cve.status()["items"][ci.ci_id]
    assert item["state"] == "auto" and item["searched"] == ["acme cam 1"]
    problem = manager.problems.problems[f"vulnerability:{ci.ci_id}"]
    assert problem.severity == "error"
    # Only product words and CVE ids went out: no names or addresses.
    sent = " ".join(str(call[1]) for call in aioclient_mock.mock_calls)
    assert "Camera" not in sent

    # A product set by hand is used instead (and validated).
    with pytest.raises(ValueError):
        manager.cve.async_set_cpe(ci.ci_id, "nope")
    manager.cve.async_set_cpe(ci.ci_id, "cpe:2.3:o:other:thing")
    assert manager.cve.status()["items"][ci.ci_id]["source"] == "manual"


async def test_options_cleanup_and_modules(hass: HomeAssistant) -> None:
    """The clean-up and modules steps store their options."""
    entry = await _setup(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "cleanup"}
    )
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"stale_days": "90", "stale_action": "hide"}
    )
    assert entry.options["stale_days"] == 90
    assert entry.options["transient_days"] == 1
    assert entry.options["follow_random_mac"] is True
    await hass.async_block_till_done()
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "modules"}
    )
    result = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"cve_enabled": True}
    )
    assert result["type"] == "create_entry"
    assert entry.options["cve_enabled"] is True
    assert entry.options["problems_enabled"] is True
    await hass.async_block_till_done()
    assert entry.runtime_data.cve is not None

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": "modules"}
    )
    assert "storage" in flow["description_placeholders"]
    await hass.config_entries.options.async_configure(
        flow["flow_id"],
        {"problems_enabled": False, "problem_events": False, "wifi_enabled": False},
    )
    await hass.async_block_till_done()
    assert entry.options["problems_enabled"] is False
    entry.runtime_data.problems.async_evaluate()
    assert entry.runtime_data.problems.problems == {}


async def test_cve_bad_api_key(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, monkeypatch
) -> None:
    """A key the NVD refuses (404) is reported, not taken as 'no product'."""
    monkeypatch.setattr(cve_mod, "DELAY_WITH_KEY", 0)
    other = MockConfigEntry(domain="some_cloud")
    other.add_to_hass(hass)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id,
        identifiers={("x", "hub")},
        name="Hub",
        manufacturer="Acme",
        model="Hub",
        sw_version="1.0",
    )
    aioclient_mock.get(
        cve_mod.NVD_CPES, status=404, headers={"message": "Invalid apiKey."}
    )
    entry = await _setup(hass, {"cve_enabled": True, "nvd_api_key": "wrong"})
    manager = entry.runtime_data
    await manager.cve.async_run()
    status = manager.cve.status()
    assert status["last_error"] == cve_mod.ERROR_API_KEY
    # It tried again without the key (the mock refuses that too here).
    calls = [
        c for c in aioclient_mock.mock_calls if str(c[1]).startswith(cve_mod.NVD_CPES)
    ]
    assert len(calls) == 2
    assert calls[0][3].get("apiKey") == "wrong" and "apiKey" not in (calls[1][3] or {})
    hub = next(c for c in manager.cis.values() if c.name == "Hub")
    assert status["items"][hub.ci_id]["state"] == "pending"

    # Any other 404 is not blamed on the key: NVD's own message is shown and
    # the rest of the check goes on.
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        cve_mod.NVD_CPES, status=404, headers={"message": "Invalid parameter"}
    )
    aioclient_mock.get(cve_mod.KEV_URL, json={"vulnerabilities": []})
    await manager.cve.async_run()
    status = manager.cve.status()
    assert status["last_error"] == "NVD cpes HTTP 404: Invalid parameter"
    assert manager.cve.last_run is not None


def test_cpe_picking_is_strict() -> None:
    """Rather no product than a wrong one."""
    assert cve_mod.model_fit("cam_10", "Cam 1") == 0  # no partial numbers
    assert cve_mod.model_fit("hue_bridge_v2", "Hue Bridge") == 0.8
    # Same product name, other maker: only offered, never chosen.
    chosen, cands = cve_mod.pick_cpe(
        {"cpe:2.3:a:otherco:hub_pro": "Otherco Hub Pro"}, "Acme", "Hub Pro"
    )
    assert chosen is None and [c["cpe"] for c in cands] == ["cpe:2.3:a:otherco:hub_pro"]
    # Shared words with another maker's product are not enough to offer it.
    chosen, cands = cve_mod.pick_cpe(
        {"cpe:2.3:a:otherco:pro_suite": "Otherco Pro Suite"}, "Acme", "Hub Pro"
    )
    assert chosen is None and cands == []
    # A user label in the model: the model is shortened from the end.
    plan = cve_mod.search_plan("Samsung", "SmartTag 2b skis")
    assert [p[0] for p in plan] == [
        "samsung smarttag 2b skis",
        "smarttag 2b skis",
        "samsung smarttag 2b",
        "samsung smarttag",
    ]
    assert plan[-1][1:] == ("smarttag", True)
    assert cve_mod.is_generic_model("2") and cve_mod.is_generic_model("v2")


def test_tracker_tag_class() -> None:
    """A tracker tag is an IoT device, not a phone or computer."""
    from custom_components.homecmdb.inventory import classify

    assert (
        classify(["x"], None, set(), {"device_tracker", "sensor"}, "SmartTag 2b")
        == "iot_device"
    )
    assert (
        classify(["x"], None, set(), {"device_tracker", "sensor"}, "Galaxy S23")
        == "client"
    )


async def test_rotating_private_mac_is_followed(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A device that changes its private MAC stays one item."""
    entry = await _setup(hass)
    manager = entry.runtime_data
    manager.async_set_network(
        _snapshot(
            NetworkClient(mac="da:00:00:00:00:01", online=True, hostname="pixel-jan"),
            NetworkClient(mac="00:11:22:00:00:09", online=True, hostname="pixel-jan"),
            NetworkClient(mac="da:00:00:00:00:07", online=True, hostname="iPhone"),
        )
    )
    first = next(
        c
        for c in manager.cis.values()
        if c.interfaces and c.interfaces[0].address == "da:00:00:00:00:01"
    )
    manager.async_set_override(first.ci_id, "area", "Zolder")

    freezer.tick(timedelta(hours=30))
    manager.async_set_network(
        _snapshot(
            NetworkClient(mac="da:00:00:00:00:02", online=True, hostname="pixel-jan"),
            NetworkClient(mac="da:00:00:00:00:08", online=True, hostname="iPhone"),
        )
    )
    pixels = [c for c in manager.cis.values() if c.hostname == "pixel-jan"]
    # The fixed (universal) MAC with the same name is another device.
    assert len(pixels) == 2
    phone = manager.cis[first.ci_id]
    assert [i.address for i in phone.interfaces] == ["da:00:00:00:00:02"]
    assert phone.previous_macs == ["da:00:00:00:00:01"]
    assert phone.area == "Zolder" and phone.online
    # "iPhone" says nothing: not folded. The old private address went away
    # more than transient_days ago, so it was forgotten.
    assert sum(1 for c in manager.cis.values() if c.hostname == "iPhone") == 1

    # Switched off: one item, not two.
    hass.config_entries.async_update_entry(entry, options={"follow_random_mac": False})
    await hass.async_block_till_done()
    manager = entry.runtime_data
    manager.async_set_network(
        _snapshot(
            NetworkClient(mac="da:00:00:00:00:03", online=True, hostname="pixel-jan"),
        )
    )
    assert sum(1 for c in manager.cis.values() if c.hostname == "pixel-jan") == 3


async def test_brief_visitors_are_hidden_sooner(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """Items seen only once are hidden after transient_days, others later."""
    entry = await _setup(hass, {"stale_days": 30, "transient_days": 2})
    manager = entry.runtime_data
    manager.async_set_network(
        _snapshot(
            NetworkClient(mac="d8:00:00:00:00:01", online=True),
            NetworkClient(mac="00:11:22:00:00:02", online=True, hostname="nas"),
        )
    )
    ids = {
        c.interfaces[0].address: c.ci_id for c in manager.cis.values() if c.interfaces
    }
    freezer.tick(timedelta(days=2))
    # The NAS stays for days; the visitor was seen once.
    manager.async_set_network(
        _snapshot(NetworkClient(mac="00:11:22:00:00:02", online=True, hostname="nas"))
    )
    freezer.tick(timedelta(days=1))
    manager.async_set_network(_snapshot())
    visitor = manager.cis[ids["d8:00:00:00:00:01"]]
    nas = manager.cis[ids["00:11:22:00:00:02"]]
    assert visitor.transient and visitor.stale
    assert not nas.transient and not nas.stale

    # 0 = like other items.
    hass.config_entries.async_update_entry(
        entry, options={"stale_days": 30, "transient_days": 0}
    )
    await hass.async_block_till_done()
    manager = entry.runtime_data
    manager.async_set_network(_snapshot())
    assert not manager.cis[ids["d8:00:00:00:00:01"]].stale


async def test_cve_manual_search(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch,
    hass_ws_client,
) -> None:
    """Search by words or CPE pattern; best fitting product first."""
    monkeypatch.setattr(cve_mod, "DELAY_NO_KEY", 0)
    other = MockConfigEntry(domain="some_cloud")
    other.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id,
        identifiers={("x", "deco")},
        name="Deco",
        manufacturer="TP-Link",
        model="Deco M5",
    )
    aioclient_mock.get(
        cve_mod.NVD_CPES,
        json={
            "totalResults": 3,
            "products": [
                {"cpe": {"cpeName": "cpe:2.3:h:tp-link:deco_x20:-:*:*:*:*:*:*:*"}},
                {
                    "cpe": {
                        "cpeName": "cpe:2.3:o:tp-link:deco_m5_firmware:1.0:*:*:*:*:*:*:*",
                        "titles": [
                            {"lang": "en", "title": "TP-Link Deco M5 Firmware 1.0"}
                        ],
                    }
                },
                {
                    "cpe": {
                        "cpeName": "cpe:2.3:h:tp-link:deco_m4:-:*:*:*:*:*:*:*",
                        "deprecated": True,
                    }
                },
            ],
        },
    )
    entry = await _setup(hass, {"cve_enabled": True})
    manager = entry.runtime_data
    ci = next(c for c in manager.cis.values() if c.ha_device_id == dev.id)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id(
        {"type": "homecmdb/cve/search", "query": "  deco  m5 ", "ci_id": ci.ci_id}
    )
    result = (await client.receive_json())["result"]
    assert result["how"] == "words" and result["query"] == "deco m5"
    assert [r["cpe"] for r in result["results"]] == [
        "cpe:2.3:o:tp-link:deco_m5_firmware",
        "cpe:2.3:h:tp-link:deco_x20",
    ]
    assert result["results"][0]["title"] == "TP-Link Deco M5 Firmware"
    params = aioclient_mock.mock_calls[-1][1].query
    assert params["keywordSearch"] == "deco m5"

    await client.send_json_auto_id(
        {"type": "homecmdb/cve/search", "query": "cpe:2.3:h:tp-link:deco_*"}
    )
    assert (await client.receive_json())["success"]
    params = aioclient_mock.mock_calls[-1][1].query
    assert params["cpeMatchString"] == "cpe:2.3:h:tp-link:deco_*:*:*:*:*:*:*:*:*"

    await client.send_json_auto_id(
        {"type": "homecmdb/cve/search", "query": "cpe:2.3:x:bad"}
    )
    assert not (await client.receive_json())["success"]
