"""Tests for folding a virtual machine into the system that runs in it."""

from custom_components.homecmdb.models import ConfigurationItem, Interface, Relationship
from custom_components.homecmdb.vm_fold import fold_virtual_machines


def _ci(ci_id: str, cls: str, **kw) -> ConfigurationItem:
    return ConfigurationItem(
        ci_id=ci_id, name=ci_id, ci_class=cls, first_seen="x", **kw
    )


def _rel(a: str, kind: str, b: str, source: str = "test") -> Relationship:
    return Relationship(a, b, kind, source)


def _fold(cis, rels, splits=(), preferred=()):
    return fold_virtual_machines(
        cis,
        rels,
        is_vm=lambda ci: ci.ci_class == "virtual_machine",
        kept_apart=lambda a, b: (a, b) in splits or (b, a) in splits,
        preferred=preferred,
    )


def test_vm_folds_into_its_system() -> None:
    """NAS and its VM become one item on the hypervisor; apps stay apart."""
    cis = {
        c.ci_id: c
        for c in (
            _ci("node", "hypervisor"),
            _ci(
                "vm",
                "virtual_machine",
                ha_device_id="dev-vm",
                ha_device_ids=["dev-vm"],
                online=True,
            ),
            _ci("nas", "hardware", interfaces=[Interface("mac", "bc:24:11:00:00:01")]),
            _ci("app", "application"),
            _ci("share", "service"),
            _ci("nic", "hardware"),
        )
    }
    rels = [
        _rel("vm", "runs_on", "node"),
        _rel("nas", "runs_on", "vm"),
        _rel("app", "runs_on", "vm"),
        _rel("share", "runs_on", "nas"),
        _rel("nic", "passthrough_to", "vm", "manual"),
    ]
    rels, folded = _fold(cis, rels)
    assert folded == {"nas": ["vm"]}
    assert "vm" not in cis
    nas = cis["nas"]
    assert nas.ci_class == "virtual_machine"
    assert nas.online is True and "dev-vm" in nas.ha_device_ids
    assert [m.record_id for m in nas.members] == ["nas", "vm"]
    got = {(r.from_ci, r.type, r.to_ci) for r in rels}
    assert got == {
        ("nas", "runs_on", "node"),
        ("app", "runs_on", "nas"),
        ("share", "runs_on", "nas"),
        ("nic", "passthrough_to", "nas"),
    }


def test_router_keeps_its_id_and_class() -> None:
    """With two systems on one VM the router wins; the other stays on it."""
    cis = {
        c.ci_id: c
        for c in (
            _ci("vm", "virtual_machine"),
            _ci("fw", "network_device"),
            _ci("other", "hardware"),
        )
    }
    rels = [_rel("fw", "runs_on", "vm"), _rel("other", "runs_on", "vm")]
    rels, folded = _fold(cis, rels, preferred=["fw"])
    assert folded == {"fw": ["vm"]}
    assert cis["fw"].ci_class == "network_device"
    assert {(r.from_ci, r.to_ci) for r in rels} == {("other", "fw")}


def test_split_keeps_them_apart() -> None:
    """After "split" in the panel the VM stays a separate item."""
    cis = {c.ci_id: c for c in (_ci("vm", "virtual_machine"), _ci("nas", "hardware"))}
    rels = [_rel("nas", "runs_on", "vm")]
    new, folded = _fold(cis, rels, splits={("vm", "nas")})
    assert folded == {} and new == rels and "vm" in cis


def test_file_system_is_never_the_system() -> None:
    """A partition named after its server ("sda1 (nas)") is not the server."""
    cis = {
        c.ci_id: c
        for c in (
            _ci("vm", "virtual_machine"),
            _ci("fs", "file_system", connection="omv"),
        )
    }
    _, folded = _fold(cis, [_rel("fs", "runs_on", "vm")])
    assert folded == {} and "vm" in cis
