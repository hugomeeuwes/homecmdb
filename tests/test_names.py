"""Tests for clearer display names."""

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from pytest_homeassistant.common import MockConfigEntry

from custom_components.homecmdb.adapters import (
    NetworkClient,
    NetworkSnapshot,
    RouterInfo,
)
from custom_components.homecmdb.const import DOMAIN
from custom_components.homecmdb.models import ConfigurationItem, Interface, Member
from custom_components.homecmdb.names import disk_name, improve_names, short_vendor

MAC = "02:11:22:ab:cd:ef"


def _ci(
    ci_id: str, name: str, source: str = "home_assistant", **kw
) -> ConfigurationItem:
    mac = kw.pop("mac", None)
    names = kw.pop("others", ())
    ci = ConfigurationItem(ci_id, name, "hardware", "", sources={"name": source}, **kw)
    if mac:
        ci.interfaces = [Interface("mac", mac)]
    ci.members = [
        Member(f"{ci_id}{i}", device_id, other, [], model=model)
        for i, (device_id, other, model) in enumerate(names)
    ]
    return ci


def _improve(*cis: ConfigurationItem, places: tuple[str, ...] = ()) -> None:
    improve_names({ci.ci_id: ci for ci in cis}, places)


def test_real_name_of_another_source() -> None:
    """A MAC, address or made-up name gives way to a real one."""
    for bad in (MAC.replace(":", ""), "Device_CDEF", "192.0.2.7", "wlan0", "*"):
        ci = _ci(
            "a", bad, mac=MAC, others=[("1", bad, None), ("2", "Porch lamp", None)]
        )
        _improve(ci)
        assert (ci.name, ci.original_name) == ("Porch lamp", bad)


def test_place_is_not_a_device_name() -> None:
    """The name of the home gets the model with it."""
    others = [("1", "Device_CDEF", None), ("2", "Home", None)]
    ci = _ci("a", "Device_CDEF", mac=MAC, model="Light Bridge", others=others)
    _improve(ci, places=("Home",))
    assert ci.name == "Light Bridge (Home)"


def test_users_names_stay() -> None:
    """Set in HomeCMDB, in Home Assistant, or added by hand."""
    others = [("2", "Porch lamp", None)]
    cis = [
        _ci("a", "wlan0", "manual", others=others),
        _ci("b", "wlan0", name_by_user=True, others=others),
        _ci("c", "wlan0", manual=True, others=others),
        _ci("d", "NAS (nas.example)", name_by_user=True),
    ]
    _improve(*cis)
    assert [c.name for c in cis] == ["wlan0"] * 3 + ["NAS (nas.example)"]
    assert not any(c.original_name or c.name_suggestion for c in cis)


def test_ordinary_names_stay() -> None:
    """Names that only look a bit technical are left alone."""
    for name in (
        "NAS01",
        "front-door",
        "lamp-2024",
        "Garage (left)",
        "Player (box5)",
        "Sensor 12",
        "Filter 12",
        "phone_1A2B",
    ):
        ci = _ci("a", name, mac=MAC)
        _improve(ci)
        assert (ci.name, ci.original_name) == (name, None)


def test_identifier_at_the_end() -> None:
    """Dropped, unless a similar item needs it to be told apart."""
    host = _ci("a", "Server (server.example)", integrations=["x"])
    other = _ci("b", "Server", integrations=["y"])
    share = _ci("c", "Music (Server (server.example))", "connection")
    fs = _ci("d", "sda1 (sda, Server (server.example))", "connection")
    _improve(host, other, share, fs)
    assert host.name == "Server"
    assert share.name == "Music (Server)"
    assert fs.name == "sda1 (sda, Server)"

    one = _ci("a", "Inverter 48231001", serial_number="48231001", integrations=["x"])
    _improve(one)
    assert one.name == "Inverter"

    pair = [
        _ci(i, f"Switch 192.0.2.{i}", integrations=["x"], ip_addresses=[f"192.0.2.{i}"])
        for i in "12"
    ]
    _improve(*pair)
    assert [c.name for c in pair] == ["Switch 192.0.2.1", "Switch 192.0.2.2"]


def test_model_instead_of_identifier() -> None:
    """A name made of the own MAC gives way to a descriptive model."""

    def meter(ci_id: str, tail: str) -> ConfigurationItem:
        return _ci(
            ci_id,
            f"meter-021122ab{tail}",
            mac=f"02:11:22:ab:{tail[:2]}:{tail[2:]}",
            model="Acme Pro Meter",
            integrations=["x"],
        )

    one = meter("a", "cdef")
    _improve(one)
    assert one.name == "Acme Pro Meter"
    two = [meter("a", "cdef"), meter("b", "0123")]
    _improve(*two)
    assert [c.name for c in two] == ["Acme Pro Meter ABCDEF", "Acme Pro Meter AB0123"]


def test_name_in_the_model_field() -> None:
    """Integrations that swap the product code and the name."""
    tags = [
        _ci(m, "EX-T5300", model=f"Tag {m}", integrations=["x"]) for m in ("keys", "2a")
    ]
    phone = _ci(
        "p",
        "AB-C123D",
        others=[("1", "AB-C123D", "Phone of Sam"), ("2", "AB-C123D", "AB-C123D")],
    )
    _improve(*tags, phone)
    assert [c.name for c in tags] == ["Tag keys", "Tag 2a"]
    assert phone.name == "Phone of Sam"


def test_network_only() -> None:
    """The maker and the end of the MAC when there is no usable host name."""
    lan = _ci("a", "wlan0", "router", mac=MAC, manufacturer="Acme Smart Inc.")
    vendor = "BRIGHT TOOLS CO.,LTD"
    fallback = _ci("b", f"{vendor} {MAC}", "router", mac=MAC, manufacturer=vendor)
    dot = _ci("c", "laptop-7.", "router")
    _improve(lan, fallback, dot)
    assert lan.name == "Acme Smart ab:cd:ef"
    assert fallback.name == "Bright Tools ab:cd:ef"
    assert dot.name == "laptop-7"


def test_guesses_are_suggested() -> None:
    """Not used by themselves, and not when the name is taken."""
    code = _ci("a", "P40000/X20", manufacturer="Acme (KGS)", model="AX1500")
    host = _ci("b", "Tv-in-kitchen", "router")
    _improve(code, host)
    assert (code.name, code.name_suggestion) == ("P40000/X20", "Acme AX1500")
    assert (host.name, host.name_suggestion) == ("Tv-in-kitchen", "Tv in kitchen")
    _improve(host, _ci("c", "TV in kitchen"))
    assert host.name_suggestion is None


def test_makers() -> None:
    """Company forms and bus names are not part of a make."""
    assert short_vendor("Signify Netherlands B.V.") == "Signify Netherlands"
    assert short_vendor("TP-LINK") == "TP-LINK"
    assert disk_name("ATA", "WDC_WD60") == "WDC WD60"
    assert disk_name("QEMU", "QEMU HARDDISK") == "QEMU HARDDISK"
    assert disk_name("unknown", None) == "unknown"


async def test_in_the_inventory(hass: HomeAssistant) -> None:
    """Own names win, and clearing them brings the clearer name back."""
    source = MockConfigEntry(domain="test")
    source.add_to_hass(hass)
    dev_reg = dr.async_get(hass)
    device = dev_reg.async_get_or_create(
        config_entry_id=source.entry_id,
        identifiers={("test", "1")},
        name="Server (server.example)",
    )
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    inv = entry.runtime_data

    def ci() -> ConfigurationItem:
        return next(c for c in inv.cis.values() if c.ha_device_id == device.id)

    assert (ci().name, ci().original_name) == ("Server", "Server (server.example)")
    inv.async_set_overrides(ci().ci_id, {"name": "Server (server.example)"})
    assert (ci().name, ci().original_name) == ("Server (server.example)", None)
    inv.async_set_overrides(ci().ci_id, {"name": None})
    assert ci().name == "Server"
    dev_reg.async_update_device(device.id, name_by_user="Box (server.example)")
    inv.async_rebuild()
    assert (ci().name, ci().original_name) == ("Box (server.example)", None)


def test_hubs_of_other_brands() -> None:
    """What the integrations of common hubs pass on.

    Taken from the Home Assistant integrations hue, tradfri, tado, bosch_shc
    and homekit_controller (which copies what the hub says).
    """
    hubs = {
        # (name, make, model): shown name
        ("Our place", "Signify", "Hue Bridge"): "Hue Bridge (Our place)",
        ("Home", "IKEA of Sweden", "DIRIGERA Hub for smart products"): (
            "DIRIGERA Hub for smart products (Home)"
        ),
        ("Gateway", "IKEA of Sweden", "E1526"): "IKEA Gateway",
        ("Our place", "Acme", "X100"): "Acme X100 (Our place)",
        ("192.0.2.9", "Bosch", "SmartHomeController"): "Bosch SmartHomeController",
        ("Aqara Hub M2-55AA", "Aqara", "HM2-G01"): "Aqara Hub M2-55AA",
        ("Homey Pro", "Athom", None): "Homey Pro",
    }
    cis = [
        _ci(str(i), name, manufacturer=make, model=model, integrations=[str(i)])
        for i, (name, make, model) in enumerate(hubs)
    ]
    improve_names({c.ci_id: c for c in cis}, (), "Our place")
    assert [c.name for c in cis] == list(hubs.values())

    # A weather forecast for the home, and a lamp named after its room.
    service = _ci("s", "Our place", model="Forecast")
    service.ci_class = "service"
    lamp = _ci("l", "Kitchen", manufacturer="Signify", model="Hue filament bulb")
    improve_names({"s": service, "l": lamp}, ("Kitchen",), "Our place")
    assert (service.name, lamp.name) == ("Our place", "Kitchen")


def test_serial_numbers_as_names() -> None:
    """Tado names devices by serial number; suggestions stay apart."""
    cis = [
        _ci(f"ci_{n}", n, manufacturer="Tado", model=m, integrations=["tado"])
        for n, m in (
            ("IB0123456789", "IB01"),
            ("VA0211112222", "VA02"),
            ("VA0211113333", "VA02"),
        )
    ]
    _improve(*cis)
    assert [c.name_suggestion for c in cis] == [
        "Tado IB01",
        "Tado VA02 2222",
        "Tado VA02 3333",
    ]


async def test_phone_on_two_networks(hass: HomeAssistant) -> None:
    """The app names the phone in its model; wifi knows it by its host name.

    On each wifi network the phone has another MAC address.
    """
    dev_reg = dr.async_get(hass)
    devices = []
    for domain, model in (("mobile_app", "AB-C123D"), ("tags", "Phone of Sam")):
        source = MockConfigEntry(domain=domain)
        source.add_to_hass(hass)
        devices.append(
            dev_reg.async_get_or_create(
                config_entry_id=source.entry_id,
                identifiers={(domain, "1")},
                name="AB-C123D",
                model=model,
            )
        )
    for n in (1, 2):  # a name that is no proof
        source = MockConfigEntry(domain=f"other{n}")
        source.add_to_hass(hass)
        dev_reg.async_get_or_create(
            config_entry_id=source.entry_id,
            identifiers={("other", str(n))},
            name="iPhone",
        )
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    inv = entry.runtime_data

    def of(device: dr.DeviceEntry) -> ConfigurationItem:
        return next(c for c in inv.cis.values() if device.id in c.ha_device_ids)

    phone = inv.async_merge([of(d).ci_id for d in devices])
    assert inv.cis[phone].name == "Phone of Sam"
    clients = {
        "24:11:22:00:00:01": "phone-of-sam",
        "52:11:22:00:00:02": "Phone-of-Sam",
        "24:11:22:00:00:03": "iphone",
    }
    inv.async_set_network(
        NetworkSnapshot(
            router=RouterInfo(name="fw"),
            clients={
                mac: NetworkClient(mac=mac, ips=[], hostname=host, online=True)
                for mac, host in clients.items()
            },
        )
    )
    found = [s for s in inv.suggestions if s.ci_a == phone]
    assert sorted(inv.cis[s.ci_b].name for s in found) == [
        "Phone-of-Sam",
        "phone-of-sam",
    ]
    assert {s.reason for s in found} == {"same_name"}
    inv.async_merge([phone, found[0].ci_b])
    assert inv.cis[phone].name == "Phone of Sam"
    assert [s.ci_b for s in inv.suggestions if s.ci_a == phone] == [found[1].ci_b]
    inv.async_dismiss(phone, found[1].ci_b)
    assert not [s for s in inv.suggestions if phone in (s.ci_a, s.ci_b)]


def test_network_clients_without_a_name() -> None:
    """Serial numbers, private MACs and one host name for several devices."""
    made = {"manufacturer": "Bright Labs Inc.", "source": "router"}
    cis = [
        _ci("a", "12ab34cd56789xyz", mac="00:11:22:00:00:01", **made),
        _ci("b", "nb-1ab23456c7.", "router", mac="00:11:22:00:00:02"),
        _ci("c", MAC, "router", mac=MAC),
        _ci("d", "camera", "router", mac="00:11:22:00:00:03"),
        _ci("e", "camera", "router", mac="00:11:22:00:00:04"),
    ]
    cis[1].manufacturer = "Intel Corporate"
    improve_names({c.ci_id: c for c in cis}, dutch=True)
    assert [c.name for c in cis] == [
        "Bright Labs (12ab34cd56789xyz)",
        "Computer (nb-1ab23456c7)",
        "Privé-MAC ab:cd:ef",
        "camera 00:00:03",
        "camera 00:00:04",
    ]
