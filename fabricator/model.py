"""Vendor-neutral fabric model for a 3-stage EVPN-VXLAN Clos.

This module is the single source of truth for addressing and BGP layout.
`static/js/model.js` is a line-for-line port of it so the in-browser
config generator produces the exact same output. `tests/test_parity.py`
enforces that, so change both files together.

Everything the templates need is precomputed here as plain strings/ints,
which keeps the templates logic-free and portable between Jinja2 (Python)
and Nunjucks (browser).
"""

from __future__ import annotations

import re

VENDORS = {
    "arista": {
        "name": "Arista",
        "os": "EOS",
        "leaf_uplink": "Ethernet{n}",  # n = 49 + spine index
        "leaf_uplink_base": 49,
        "spine_downlink": "Ethernet{n}",  # n = 1 + leaf index
        "spine_downlink_base": 1,
        "host_port": "Ethernet1",
    },
    "cisco": {
        "name": "Cisco",
        "os": "NX-OS",
        "leaf_uplink": "Ethernet1/{n}",
        "leaf_uplink_base": 49,
        "spine_downlink": "Ethernet1/{n}",
        "spine_downlink_base": 1,
        "host_port": "Ethernet1/1",
    },
    "juniper": {
        "name": "Juniper",
        "os": "Junos",
        "leaf_uplink": "et-0/0/{n}",
        "leaf_uplink_base": 48,
        "spine_downlink": "et-0/0/{n}",
        "spine_downlink_base": 0,
        "host_port": "xe-0/0/0",
    },
}

LIMITS = {"spines": (1, 8), "leaves": (1, 64), "max_supernet_prefix": 22}

DEFAULTS = {
    "asn_base": 65000,
    "supernet": "10.0.0.0/16",
    "spines": 2,
    "leaves": 4,
    "tenant_prefix": 24,
    "anycast_mac": "02:1c:73:00:00:01",
    "vrfs": [
        {"name": "TENANT-A", "vlans": [{"id": 10, "name": "WEB"}, {"id": 20, "name": "APP"}]},
    ],
}


class FabricError(ValueError):
    """Raised for invalid generator input; message is user-facing."""


def to_int(value, label: str) -> int:
    text = str(value).strip()
    if not re.fullmatch(r"[0-9]{1,10}", text):
        raise FabricError(f"{label} must be a whole number (got '{value}')")
    return int(text)


def clean_name(value: str) -> str:
    return re.sub(r"[^A-Z0-9_-]", "-", str(value).strip().upper())[:32]


# ---------------------------------------------------------------- IPv4 helpers
def ip_to_int(ip: str) -> int:
    parts = ip.strip().split(".")
    if len(parts) != 4:
        raise FabricError(f"Invalid IPv4 address: {ip}")
    n = 0
    for p in parts:
        if not re.fullmatch(r"[0-9]{1,3}", p) or int(p) > 255:
            raise FabricError(f"Invalid IPv4 address: {ip}")
        n = n * 256 + int(p)
    return n


def int_to_ip(n: int) -> str:
    return ".".join(str((n >> s) & 255) for s in (24, 16, 8, 0))


def parse_prefix(cidr: str) -> tuple[int, int]:
    if "/" not in cidr:
        raise FabricError(f"Supernet must be in CIDR form, e.g. 10.0.0.0/16 (got {cidr})")
    ip, plen = cidr.strip().split("/", 1)
    if not re.fullmatch(r"[0-9]{1,2}", plen) or not 0 <= int(plen) <= 32:
        raise FabricError(f"Invalid prefix length in {cidr}")
    plen_i = int(plen)
    base = ip_to_int(ip)
    mask = (0xFFFFFFFF << (32 - plen_i)) & 0xFFFFFFFF if plen_i else 0
    if base & mask != base:
        raise FabricError(f"{cidr} has host bits set; did you mean {int_to_ip(base & mask)}/{plen_i}?")
    return base, plen_i


def mac_formats(mac: str) -> dict:
    hexs = re.sub(r"[:.\-]", "", mac.strip().lower())
    if not re.fullmatch(r"[0-9a-f]{12}", hexs):
        raise FabricError(f"Invalid MAC address: {mac}")
    return {
        "colon": ":".join(hexs[i : i + 2] for i in range(0, 12, 2)),
        "dotted": ".".join(hexs[i : i + 4] for i in range(0, 12, 4)),
    }


# ---------------------------------------------------------------- the model
def build_fabric(params: dict, vendor: str) -> dict:
    if vendor not in VENDORS:
        raise FabricError(f"Unknown vendor: {vendor}")
    vp = VENDORS[vendor]
    p = {**DEFAULTS, **{k: v for k, v in params.items() if v is not None}}

    asn_base = to_int(p["asn_base"], "Base ASN")
    n_sp = to_int(p["spines"], "Spines")
    n_lf = to_int(p["leaves"], "Leaves")
    tprefix = to_int(p["tenant_prefix"], "Tenant prefix")

    lo, hi = LIMITS["spines"]
    if not lo <= n_sp <= hi:
        raise FabricError(f"Spines must be between {lo} and {hi}")
    lo, hi = LIMITS["leaves"]
    if not lo <= n_lf <= hi:
        raise FabricError(f"Leaves must be between {lo} and {hi}")
    if not 1 <= asn_base <= 4294967294 - n_lf - 1:
        raise FabricError("Base ASN out of range")

    base, plen = parse_prefix(p["supernet"])
    if plen > LIMITS["max_supernet_prefix"]:
        raise FabricError(f"Supernet must be /{LIMITS['max_supernet_prefix']} or larger (got /{plen})")

    # Split the supernet into four equal blocks.
    qsize = 2 ** (32 - plen - 2)
    blocks = {
        "loopback0": base,
        "loopback1": base + qsize,
        "p2p": base + 2 * qsize,
        "tenant": base + 3 * qsize,
    }
    qlen = plen + 2
    if n_sp + n_lf + 1 > qsize:
        raise FabricError("Supernet too small for router-id loopbacks")
    if 2 * n_sp * n_lf > qsize:
        raise FabricError("Supernet too small for point-to-point links")
    if not 8 <= tprefix <= 30 or tprefix < qlen:
        raise FabricError(f"Tenant subnet prefix must be between /{max(8, qlen)} and /30")

    # Tenants: VLANs, VNIs, subnets.
    vrfs_in = p["vrfs"]
    if not vrfs_in:
        raise FabricError("At least one VRF is required")
    tsize = 2 ** (32 - tprefix)
    seen_vlans: set[int] = set()
    vrfs = []
    t_index = 0
    for vi, vrf in enumerate(vrfs_in):
        name = str(vrf["name"]).strip().upper()
        if not re.fullmatch(r"[A-Z0-9_-]{1,32}", name):
            raise FabricError(f"Invalid VRF name: {vrf['name']}")
        l3vni = to_int(vrf.get("l3vni") or 50001 + vi, "L3VNI")
        l3vni_vlan = to_int(vrf.get("l3vni_vlan") or 3001 + vi, "L3VNI VLAN")
        # RTs are written VNI:VNI (type-0, 2-byte admin field), so keep L3VNIs <= 65535
        # and clear of the 10002-12999 range used by L2VNIs.
        if not 13000 <= l3vni <= 65535:
            raise FabricError(f"L3VNI {l3vni} must be between 13000 and 65535")
        if not 3000 <= l3vni_vlan <= 4094 or l3vni_vlan in seen_vlans:
            raise FabricError(f"L3VNI VLAN {l3vni_vlan} must be unique and between 3000 and 4094")
        seen_vlans.add(l3vni_vlan)
        vlans = []
        for v in vrf["vlans"]:
            vid = to_int(v["id"], "VLAN ID")
            if not 2 <= vid <= 2999:
                raise FabricError(f"VLAN {vid} out of range (2-2999; 3000+ reserved for L3VNI VLANs)")
            if vid in seen_vlans:
                raise FabricError(f"VLAN {vid} is defined twice")
            seen_vlans.add(vid)
            if (t_index + 1) * tsize > qsize:
                raise FabricError("Supernet too small for the tenant subnets requested")
            net = blocks["tenant"] + t_index * tsize
            t_index += 1
            vlans.append(
                {
                    "id": vid,
                    "name": clean_name(v.get("name") or f"VLAN{vid}"),
                    "vni": 10000 + vid,
                    "subnet": f"{int_to_ip(net)}/{tprefix}",
                    "gateway": int_to_ip(net + 1),
                    "gateway_cidr": f"{int_to_ip(net + 1)}/{tprefix}",
                    "rt": f"{10000 + vid}:{10000 + vid}",
                }
            )
        vrfs.append(
            {
                "name": name,
                "l3vni": l3vni,
                "l3vni_vlan": l3vni_vlan,
                "rt": f"{l3vni}:{l3vni}",
                "vlans": vlans,
            }
        )
    all_vlans = [v for vrf in vrfs for v in vrf["vlans"]]

    # Devices.
    spines = []
    for i in range(n_sp):
        spines.append(
            {
                "name": f"spine{i + 1}",
                "role": "spine",
                "index": i,
                "asn": asn_base,
                "router_id": int_to_ip(blocks["loopback0"] + 1 + i),
                "interfaces": [],
                "underlay_peers": [],
                "overlay_peers": [],
            }
        )
    leaves = []
    for j in range(n_lf):
        leaves.append(
            {
                "name": f"leaf{j + 1}",
                "role": "leaf",
                "index": j,
                "asn": asn_base + 1 + j,
                "router_id": int_to_ip(blocks["loopback0"] + 1 + n_sp + j),
                "vtep_ip": int_to_ip(blocks["loopback1"] + 1 + j),
                "interfaces": [],
                "underlay_peers": [],
                "overlay_peers": [],
                "host_port": vp["host_port"],
            }
        )

    links = []
    for j, lf in enumerate(leaves):
        for i, sp in enumerate(spines):
            k = j * n_sp + i
            net = blocks["p2p"] + 2 * k
            sp_ip, lf_ip = int_to_ip(net), int_to_ip(net + 1)
            sp_if = vp["spine_downlink"].format(n=vp["spine_downlink_base"] + j)
            lf_if = vp["leaf_uplink"].format(n=vp["leaf_uplink_base"] + i)
            links.append(
                {
                    "a": sp["name"], "a_if": sp_if, "a_ip": sp_ip,
                    "b": lf["name"], "b_if": lf_if, "b_ip": lf_ip,
                    "subnet": f"{int_to_ip(net)}/31",
                }
            )
            sp["interfaces"].append(
                {"name": sp_if, "ip": f"{sp_ip}/31", "description": f"to {lf['name']} {lf_if}"}
            )
            lf["interfaces"].append(
                {"name": lf_if, "ip": f"{lf_ip}/31", "description": f"to {sp['name']} {sp_if}"}
            )
            sp["underlay_peers"].append({"ip": lf_ip, "asn": lf["asn"], "name": lf["name"]})
            lf["underlay_peers"].append({"ip": sp_ip, "asn": sp["asn"], "name": sp["name"]})
        # EVPN overlay: loopback-to-loopback eBGP multihop, one session per leaf/spine pair.
        for sp in spines:
            sp["overlay_peers"].append({"ip": lf["router_id"], "asn": lf["asn"], "name": lf["name"]})
            lf["overlay_peers"].append({"ip": sp["router_id"], "asn": sp["asn"], "name": sp["name"]})

    macs = mac_formats(p["anycast_mac"])

    plan = {
        "blocks": [
            {"name": "Router-ID loopbacks (Loopback0)", "prefix": f"{int_to_ip(blocks['loopback0'])}/{qlen}"},
            {"name": "VTEP loopbacks (Loopback1)", "prefix": f"{int_to_ip(blocks['loopback1'])}/{qlen}"},
            {"name": "Point-to-point /31s", "prefix": f"{int_to_ip(blocks['p2p'])}/{qlen}"},
            {"name": "Tenant subnets", "prefix": f"{int_to_ip(blocks['tenant'])}/{qlen}"},
        ],
        "links": links,
    }

    return {
        "vendor": vendor,
        "vendor_name": vp["name"],
        "os": vp["os"],
        "params": {
            "asn_base": asn_base,
            "supernet": f"{int_to_ip(base)}/{plen}",
            "spines": n_sp,
            "leaves": n_lf,
            "tenant_prefix": tprefix,
        },
        "spine_asn": asn_base,
        "anycast_mac": macs["colon"],
        "anycast_mac_dotted": macs["dotted"],
        "max_paths": max(n_sp, 2),
        "vrfs": vrfs,
        "vlans": all_vlans,
        "spines": spines,
        "leaves": leaves,
        "devices": spines + leaves,
        "plan": plan,
    }
