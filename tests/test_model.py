import ipaddress
import re

import pytest

from fabricator.model import FabricError, build_fabric
from fabricator.render import render_fabric

VENDORS = ("arista", "cisco", "juniper")


@pytest.mark.parametrize("vendor", VENDORS)
@pytest.mark.parametrize("spines,leaves", [(1, 1), (2, 4), (4, 32), (8, 64)])
def test_addresses_unique_and_inside_supernet(vendor, spines, leaves):
    f = build_fabric({"spines": spines, "leaves": leaves, "supernet": "10.0.0.0/16"}, vendor)
    supernet = ipaddress.ip_network("10.0.0.0/16")
    addrs = [d["router_id"] for d in f["devices"]] + [lf["vtep_ip"] for lf in f["leaves"]]
    addrs += [i["ip"].split("/")[0] for d in f["devices"] for i in d["interfaces"]]
    assert len(addrs) == len(set(addrs))
    assert all(ipaddress.ip_address(a) in supernet for a in addrs)
    subnets = [ipaddress.ip_network(v["subnet"]) for v in f["vlans"]]
    subnets += [ipaddress.ip_network(l["subnet"]) for l in f["plan"]["links"]]
    for i, a in enumerate(subnets):
        for b in subnets[i + 1:]:
            assert not a.overlaps(b)


def test_bgp_mesh_is_complete():
    f = build_fabric({"spines": 3, "leaves": 5}, "arista")
    for sp in f["spines"]:
        assert len(sp["underlay_peers"]) == 5 and len(sp["overlay_peers"]) == 5
    for lf in f["leaves"]:
        assert {p["asn"] for p in lf["underlay_peers"]} == {f["spine_asn"]}
        assert len(lf["overlay_peers"]) == 3
    assert len({lf["asn"] for lf in f["leaves"]}) == 5


def test_p2p_ends_are_in_same_31():
    f = build_fabric({}, "cisco")
    for link in f["plan"]["links"]:
        net = ipaddress.ip_network(link["subnet"])
        assert ipaddress.ip_address(link["a_ip"]) in net
        assert ipaddress.ip_address(link["b_ip"]) in net


@pytest.mark.parametrize(
    "params,msg",
    [
        ({"supernet": "10.0.0.0/23"}, "or larger"),
        ({"supernet": "10.0.0.5/16"}, "host bits"),
        ({"spines": 0}, "Spines"),
        ({"leaves": 65}, "Leaves"),
        ({"supernet": "10.0.0.0/22", "spines": 8, "leaves": 64}, "too small"),
        ({"vrfs": [{"name": "A", "vlans": [{"id": 3001}]}]}, "out of range"),
        ({"vrfs": [{"name": "bad name!", "vlans": [{"id": 10}]}]}, "Invalid VRF"),
    ],
)
def test_rejects_bad_input(params, msg):
    with pytest.raises(FabricError, match=msg):
        build_fabric(params, "arista")


@pytest.mark.parametrize("vendor", VENDORS)
def test_configs_render_and_reference_every_peer(vendor):
    fabric, configs = render_fabric({"spines": 2, "leaves": 3}, vendor)
    assert set(configs) == {"spine1", "spine2", "leaf1", "leaf2", "leaf3"}
    for d in fabric["devices"]:
        cfg = configs[d["name"]]
        for peer in d["underlay_peers"] + d["overlay_peers"]:
            assert peer["ip"] in cfg
        assert "{{" not in cfg and "{%" not in cfg
        assert not re.search(r"\n\s*\n\s*\n", cfg), "no stray blank-line runs"
    for v in fabric["vlans"]:
        assert str(v["vni"]) in configs["leaf1"]
