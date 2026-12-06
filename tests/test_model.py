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


@pytest.mark.parametrize("vendor,irb,bum,ok", [
    ("arista", "asymmetric", "multicast", True),
    ("cisco", "asymmetric", "ingress", False),
    ("cisco", "symmetric", "multicast", True),
    ("juniper", "asymmetric", "ingress", True),
    ("juniper", "symmetric", "multicast", False),
])
def test_vendor_option_support(vendor, irb, bum, ok):
    params = {"irb_mode": irb, "bum_mode": bum}
    if ok:
        build_fabric(params, vendor)
    else:
        with pytest.raises(FabricError):
            build_fabric(params, vendor)


@pytest.mark.parametrize("vendor", ["arista", "cisco"])
def test_multicast_rendering(vendor):
    fabric, configs = render_fabric({"bum_mode": "multicast", "spines": 2, "leaves": 2}, vendor)
    rp = fabric["rp_address"]
    assert ipaddress.ip_address(rp) not in {ipaddress.ip_address(d["router_id"]) for d in fabric["devices"]}
    groups = [v["mcast_group"] for v in fabric["vlans"]]
    assert len(set(groups)) == len(groups)
    for sp in fabric["spines"]:
        cfg = configs[sp["name"]]
        assert rp in cfg
        for other in fabric["spines"]:
            assert f"{rp} {other['router_id']}" in cfg  # anycast-RP set
    leaf = configs["leaf1"]
    assert all(g in leaf for g in groups)
    assert "ingress-replication" not in leaf


@pytest.mark.parametrize("vendor", ["arista", "juniper"])
def test_asymmetric_has_no_l3vni(vendor):
    fabric, configs = render_fabric({"irb_mode": "asymmetric"}, vendor)
    l3vni = f"vni {fabric['vrfs'][0]['l3vni']}"
    assert l3vni not in configs["leaf1"]
    _, sym = render_fabric({"irb_mode": "symmetric"}, vendor)
    assert l3vni in sym["leaf1"]


def test_multihoming_needs_even_leaves():
    with pytest.raises(FabricError, match="even"):
        build_fabric({"mh_mode": "esi", "leaves": 3}, "arista")
    with pytest.raises(FabricError):
        build_fabric({"mh_mode": "mlag"}, "juniper")


@pytest.mark.parametrize("vendor", VENDORS)
def test_esi_pairs(vendor):
    f = build_fabric({"mh_mode": "esi", "leaves": 6}, vendor)
    lv = f["leaves"]
    esis = [lv[i]["mh"]["esi"] for i in range(0, 6, 2)]
    assert len(set(esis)) == 3
    for i in range(0, 6, 2):
        a, b = lv[i]["mh"], lv[i + 1]["mh"]
        assert a["esi"] == b["esi"] and a["lacp_system_id"] == b["lacp_system_id"]
        assert a["peer"] == lv[i + 1]["name"]
    assert len({l["asn"] for l in lv}) == 6  # ESI keeps per-leaf ASNs


@pytest.mark.parametrize("vendor", ["arista", "cisco"])
def test_mlag_vpc_pairs(vendor):
    f = build_fabric({"mh_mode": "mlag", "leaves": 4, "spines": 4}, vendor)
    lv = f["leaves"]
    for i in (0, 2):
        a, b = lv[i], lv[i + 1]
        assert a["asn"] == b["asn"]
        assert a["mh"]["vip"] == b["mh"]["vip"]
        assert a["mh"]["peer_remote"] == b["mh"]["peer_local"].split("/")[0]
        assert a["mh"]["l3_remote"] == b["mh"]["l3_local"].split("/")[0]
        if vendor == "arista":
            assert a["vtep_ip"] == b["vtep_ip"] == a["mh"]["vip"]
        else:
            assert a["vtep_ip"] != b["vtep_ip"]  # PIPs differ, VIP shared
    assert lv[0]["asn"] != lv[2]["asn"]
    # all /31s (fabric + peer links) are distinct and inside the p2p block
    nets = [l["subnet"] for l in f["plan"]["links"]]
    nets += [p["peer_subnet"] for p in f["plan"]["pairs"]] + [p["l3_subnet"] for p in f["plan"]["pairs"]]
    assert len(nets) == len(set(nets))
    p2p = ipaddress.ip_network(f["plan"]["blocks"][2]["prefix"])
    assert all(ipaddress.ip_network(n).subnet_of(p2p) for n in nets)
