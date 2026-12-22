"""Tests for the openmediavault connection (disks, file systems, updates)."""

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
    AiohttpClientMockResponse,
)

from custom_components.homecmdb.const import DOMAIN

URL = "http://192.168.100.5"
OMV = {
    "id": "omv1",
    "adapter": "omv",
    "url": "192.168.100.5",
    "username": "admin",
    "password": "secret",
}
ANSWERS = {
    ("System", "getInformation"): {
        "hostname": "omv.lan",
        "version": "7.4.17-1 (Sandworm)",
        "availablePkgUpdates": 2,
    },
    ("DiskMgmt", "enumerateDevices"): [
        {
            "devicename": "sda",
            "devicefile": "/dev/disk/by-id/ata-WDC_WD40EFRX_1",
            "canonicaldevicefile": "/dev/sda",
            "model": "WDC WD40EFRX-68N",
            "vendor": "ATA",
            "serialnumber": "WD-123",
            "size": "4000787030016",
            "isroot": False,
        },
        {
            "devicename": "sdb",
            "devicefile": "/dev/sdb",
            "model": "QEMU HARDDISK",
            "vendor": "QEMU",
            "serialnumber": "drive-scsi0",
            "size": "34359738368",
            "isroot": True,
        },
    ],
    ("Smart", "getList"): {
        "total": 1,
        "data": [
            {
                "canonicaldevicefile": "/dev/sda",
                "overallstatus": "BAD_SECTOR",
                "temperature": 38,
            },
            # SMART unreadable (virtual disk): BAD_STATUS without temperature.
            {
                "devicefile": "/dev/sdb",
                "overallstatus": "BAD_STATUS",
                "temperature": "",
            },
        ],
    },
    ("FileSystemMgmt", "enumerateFilesystems"): [
        {
            "devicename": "sda1",
            "label": "data",
            "type": "ext4",
            "mounted": True,
            "mountpoint": "/srv/dev-disk-by-uuid-1",
            "size": "3936818806784",
            "available": "196840940339",
            "percentage": 95,
        },
        {"devicename": "sdb1", "label": "usb", "mounted": False},
    ],
    ("ShareMgmt", "getList"): {
        "total": 1,
        "data": [
            {
                "uuid": "sf1",
                "name": "photos",
                "reldirpath": "photos/",
                "mountpoint": "/srv/dev-disk-by-uuid-1",
                "comment": "",
            }
        ],
    },
    ("SMB", "getShareList"): {
        "total": 1,
        "data": [
            {"sharedfolderref": "sf1", "enable": True, "guest": "no", "readonly": False}
        ],
    },
    ("NFS", "getShareList"): {
        "total": 1,
        "data": [{"sharedfolderref": "sf1", "client": "192.168.100.0/24"}],
    },
    ("Apt", "enumerateUpgraded"): [
        {"name": "openmediavault", "oldversion": "7.4.17-1", "version": "7.4.18-1"},
        {"name": "docker-ce", "oldversion": "27.3.1", "version": "27.4.0"},
    ],
}


def _mock_omv(aioclient_mock: AiohttpClientMocker, calls: list) -> None:
    async def answer(method, url, data):
        key = (data["service"], data["method"])
        calls.append(key)
        if key == ("Session", "login"):
            ok = data["params"]["password"] == "secret"
            return AiohttpClientMockResponse(
                method,
                url,
                json={"response": {"authenticated": True}, "error": None}
                if ok
                else {
                    "response": None,
                    "error": {"code": 5001, "message": "Incorrect"},
                },
                cookies={"X-OPENMEDIAVAULT-SESSIONID": "s1"} if ok else None,
            )
        return AiohttpClientMockResponse(
            method, url, json={"response": ANSWERS.get(key), "error": None}
        )

    aioclient_mock.post(f"{URL}/rpc.php", side_effect=answer)


async def test_omv_storage(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The NAS gets file systems and updates; disks become hardware CIs."""
    calls: list = []
    _mock_omv(aioclient_mock, calls)
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": [OMV]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    inv = entry.runtime_data
    nas = next(c for c in inv.cis.values() if c.connection == "omv" and c.name == "omv")
    assert nas.firmware == "7.4.17-1"
    assert nas.storage["filesystems"] == [
        {
            "label": "data",
            "device": "sda1",
            "disk": None,
            "type": "ext4",
            "mountpoint": "/srv/dev-disk-by-uuid-1",
            "size": 3936818806784,
            "available": 196840940339,
            "used_percent": 95,
        }
    ]
    disk = next(c for c in inv.cis.values() if c.serial_number == "WD-123")
    assert disk.name == "ATA WDC WD40EFRX-68N (sda, omv)"
    assert disk.storage["smart"] == "BAD_SECTOR"
    rels = {(r.from_ci, r.type, r.to_ci) for r in inv.relationships}
    assert (disk.ci_id, "part_of", nas.ci_id) in rels
    # The partition is an item of its own, on its disk (sda1 on sda).
    (fs,) = [c for c in inv.cis.values() if c.ci_class == "file_system"]
    assert fs.name == "data (sda1, omv)"
    assert fs.storage["filesystem"]["used_percent"] == 95
    assert (fs.ci_id, "part_of", disk.ci_id) in rels
    vdisk = next(c for c in inv.cis.values() if c.serial_number == "drive-scsi0")
    assert "smart" not in vdisk.storage
    assert calls[-1] == ("Session", "logout")
    share = next(c for c in inv.cis.values() if c.name == "photos (omv)")
    assert share.ci_class == "service"
    assert share.storage["share"] == {
        "name": "photos",
        "path": "/srv/dev-disk-by-uuid-1/photos",
        "filesystem": "data",
        "comment": None,
        "protocols": ["SMB", "NFS"],
        "guest": False,
        "read_only": False,
        "nfs_clients": ["192.168.100.0/24"],
    }
    assert (share.ci_id, "runs_on", nas.ci_id) in rels

    inv.problems.async_evaluate()
    found = {(p.rule, p.ci_ids[0]): p for p in inv.problems.problems.values()}
    assert found[("storage_problem", nas.ci_id)].severity == "error"
    assert found[("storage_problem", disk.ci_id)].details["name"] == "SMART: BAD_SECTOR"
    assert ("storage_problem", vdisk.ci_id) not in found
    update = found[("update_available", nas.ci_id)]
    assert update.details["count"] == 2
    assert update.details["packages"] == ["openmediavault", "docker-ce"]


async def test_omv_wrong_password(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A refused login is an authentication error."""
    from custom_components.homecmdb.adapters import AdapterAuthError
    from custom_components.homecmdb.connections import create_connection_adapter

    _mock_omv(aioclient_mock, [])
    adapter = create_connection_adapter(hass, {**OMV, "password": "wrong"})
    try:
        await adapter.async_get_data()
    except AdapterAuthError as err:
        assert "Incorrect" in str(err)
    else:
        raise AssertionError("no error")


def test_disk_of_file_system() -> None:
    """The disk as reported, else from the partition's name."""
    from custom_components.homecmdb.connection_merge import _disk_of

    disks = {"sda": "a", "nvme0n1": "n", "md0": "m"}
    assert _disk_of({"device": "dm-0", "disk": "sda"}, disks) == "a"
    assert _disk_of({"device": "sda12"}, disks) == "a"
    assert _disk_of({"device": "nvme0n1p2"}, disks) == "n"
    assert _disk_of({"device": "md0"}, disks) == "m"
    assert _disk_of({"device": "sdb1"}, disks) is None


async def test_file_system_of_merged_disk(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """A disk merged with an integration's device keeps its partitions."""
    from homeassistant.helpers import device_registry as dr

    reg = dr.async_get(hass)
    source = MockConfigEntry(domain="nas")
    source.add_to_hass(hass)
    device = reg.async_get_or_create(
        config_entry_id=source.entry_id,
        identifiers={("nas", "x:disk:ata-WDC_WD40EFRX-68N_WD-123")},
        name="WDC WD40EFRX-68N (sda1)",
        configuration_url=URL,
    )
    _mock_omv(aioclient_mock, [])
    entry = MockConfigEntry(domain=DOMAIN, options={"connections": [OMV]})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    inv = entry.runtime_data

    def ha_disk():
        return next(c for c in inv.cis.values() if device.id in c.ha_device_ids)

    made = next(c for c in inv.cis.values() if c.serial_number == "WD-123").ci_id
    merged = inv.async_merge([ha_disk().ci_id, made])
    fs = next(c for c in inv.cis.values() if c.ci_class == "file_system")
    assert made not in inv.cis and ha_disk().ci_class == "hardware"
    rels = {(r.from_ci, r.type, r.to_ci) for r in inv.relationships}
    assert (fs.ci_id, "part_of", merged) in rels
