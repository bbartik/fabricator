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
        "lag": "Port-Channel{n}",
        "peer_link_po": "Port-Channel1000",
        "peer_link_ports": ["Ethernet47", "Ethernet48"],
        "keepalive_port": "",
        "mlag_term": "MLAG",
        "supports": {"irb_mode": ["symmetric", "asymmetric"], "bum_mode": ["ingress", "multicast"],
                     "mh_mode": ["none", "esi", "mlag"]},
    },
    "cisco": {
        "name": "Cisco",
        "os": "NX-OS",
        "leaf_uplink": "Ethernet1/{n}",
        "leaf_uplink_base": 49,
        "spine_downlink": "Ethernet1/{n}",
        "spine_downlink_base": 1,
        "host_port": "Ethernet1/1",
        "lag": "port-channel{n}",
        "peer_link_po": "port-channel500",
        "peer_link_ports": ["Ethernet1/47", "Ethernet1/48"],
        "keepalive_port": "Ethernet1/46",
        "mlag_term": "vPC",
        "supports": {"irb_mode": ["symmetric"], "bum_mode": ["ingress", "multicast"],
                     "mh_mode": ["none", "esi", "mlag"]},
    },
    "juniper": {
        "name": "Juniper",
        "os": "Junos",
        "leaf_uplink": "et-0/0/{n}",
        "leaf_uplink_base": 48,
        "spine_downlink": "et-0/0/{n}",
        "spine_downlink_base": 0,
        "host_port": "xe-0/0/0",
        "lag": "ae{n}",
        "peer_link_po": "",
        "peer_link_ports": [],
        "keepalive_port": "",
        "mlag_term": "MC-LAG",
        "supports": {"irb_mode": ["symmetric", "asymmetric"], "bum_mode": ["ingress"],
                     "mh_mode": ["none", "esi"]},
    },
}

# Why a vendor lacks an option; shown to the user instead of a config.
UNSUPPORTED = {
    ("cisco", "irb_mode", "asymmetric"):
        "NX-OS VXLAN EVPN implements symmetric IRB only; asymmetric IRB is not an option on Nexus 9000.",
    ("juniper", "bum_mode", "multicast"):
        "Junos EVPN-VXLAN on QFX floods BUM with ingress replication; PIM underlay multicast is "
        "used for static (non-EVPN) VXLAN. Use ingress replication for this design.",
    ("juniper", "mh_mode", "mlag"):
        "Junos multihomes EVPN-VXLAN hosts with ESI-LAG; MC-LAG is not combined with an "
        "EVPN-VXLAN fabric. Use ESI multihoming.",
}

MODES = {
    "irb_mode": {"symmetric": "Symmetric IRB", "asymmetric": "Asymmetric IRB"},
    "bum_mode": {"ingress": "Ingress replication", "multicast": "Underlay multicast (PIM ASM)"},
    "mh_mode": {"none": "Single-homed hosts", "esi": "EVPN ESI multihoming", "mlag": "MLAG / vPC"},
}

MH_EMPTY = {
    "pair": 0, "peer": "", "host_lag": "", "lag_id": 0,
    "esi": "", "es_rt": "", "lacp_system_id": "", "es_number": 0, "es_system_mac": "",
    "domain": "", "role_priority": 0, "vip": "",
    "peer_link_po": "", "peer_link_ports": [], "keepalive_port": "",
    "peer_local": "", "peer_local_ip": "", "peer_remote": "", "l3_local": "", "l3_remote": "",
}

LIMITS = {"spines": (1, 8), "leaves": (1, 64), "max_supernet_prefix": 22}

DEFAULTS = {
    "asn_base": 65000,
    "supernet": "10.0.0.0/16",
    "spines": 2,
    "leaves": 4,
    "tenant_prefix": 24,
    "anycast_mac": "02:1c:73:00:00:01",
    "irb_mode": "symmetric",
    "bum_mode": "ingress",
    "mh_mode": "none",
    "mcast_range": "239.1.0.0/16",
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

    modes = {}
    for key, choices in MODES.items():
        val = str(p[key]).strip().lower()
        if val not in choices:
            raise FabricError(f"{key} must be one of: {', '.join(choices)}")
        if val not in vp["supports"][key]:
            raise FabricError(UNSUPPORTED[(vendor, key, val)])
        modes[key] = val
    symmetric = modes["irb_mode"] == "symmetric"
    multicast = modes["bum_mode"] == "multicast"
    mh = modes["mh_mode"]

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
    if mh != "none" and n_lf % 2:
        raise FabricError("Multihoming pairs leaves, so the leaf count must be even")
    n_pairs = n_lf // 2 if mh != "none" else 0
    if n_sp + n_lf + 2 > qsize or n_lf + n_pairs + 1 > qsize:
        raise FabricError("Supernet too small for router-id loopbacks")
    if 2 * n_sp * n_lf + (4 * n_pairs if mh == "mlag" else 0) > qsize:
        raise FabricError("Supernet too small for point-to-point links")
    if not 8 <= tprefix <= 30 or tprefix < qlen:
        raise FabricError(f"Tenant subnet prefix must be between /{max(8, qlen)} and /30")

    # Underlay multicast: anycast RP from the top of the Loopback0 block, one ASM group per L2VNI.
    rp_address = ""
    mcast_range = ""
    mbase = 0
    msize = 0
    if multicast:
        rp_address = int_to_ip(blocks["loopback0"] + qsize - 2)
        mbase, mplen = parse_prefix(str(p["mcast_range"]))
        first = mbase // 2 ** 24
        if not 224 <= first <= 239 or first == 232 or mplen > 28 or mbase < ip_to_int("224.0.1.0"):
            raise FabricError("Multicast range must be an ASM block inside 224.0.1.0-239.255.255.255 "
                              "(not 232/8 SSM), /28 or larger")
        mcast_range = f"{int_to_ip(mbase)}/{mplen}"
        msize = 2 ** (32 - mplen)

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
            group = ""
            if multicast:
                if t_index + 2 > msize:
                    raise FabricError("Multicast range too small for one group per VNI")
                group = int_to_ip(mbase + 1 + t_index)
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
                    "mcast_group": group,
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
                # MLAG/vPC pairs share an ASN (they iBGP over the peer link); otherwise one per leaf.
                "asn": asn_base + 1 + (j // 2 if mh == "mlag" else j),
                "router_id": int_to_ip(blocks["loopback0"] + 1 + n_sp + j),
                "vtep_ip": int_to_ip(blocks["loopback1"] + 1 + j),
                "interfaces": [],
                "underlay_peers": [],
                "overlay_peers": [],
                "host_port": vp["host_port"],
                "mh": dict(MH_EMPTY, peer_link_ports=[]),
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

    # Multihoming: leaves 2k-1/2k form pair k; one dual-homed host LAG per pair.
    pairs = []
    for k in range(1, n_pairs + 1):
        a, b = leaves[2 * k - 2], leaves[2 * k - 1]
        hex20 = "000000000000" + format(k, "04x") + "0001"  # type-0 ESI, 10 bytes
        lacp_hex = "02000000" + format(k, "04x")
        vip = int_to_ip(blocks["loopback1"] + 1 + n_lf + (k - 1))
        pnet = blocks["p2p"] + 2 * n_sp * n_lf + 4 * (k - 1)  # two /31s per pair
        pair = {"index": k, "a": a["name"], "b": b["name"], "esi": "", "vip": "",
                "peer_subnet": "", "l3_subnet": ""}
        for pos, (me, other) in enumerate(((a, b), (b, a))):
            m = me["mh"]
            m["pair"] = k
            m["peer"] = other["name"]
            m["lag_id"] = 1
            m["host_lag"] = vp["lag"].format(n=1 if vendor != "juniper" else 0)
            if mh == "esi":
                m["esi"] = ":".join(hex20[i:i + 2] for i in range(0, 20, 2)) if vendor == "juniper" \
                    else ":".join(hex20[i:i + 4] for i in range(0, 20, 4))
                m["es_rt"] = ":".join(hex20[i:i + 2] for i in range(8, 20, 2))
                m["lacp_system_id"] = ":".join(lacp_hex[i:i + 2] for i in range(0, 12, 2)) \
                    if vendor == "juniper" else ".".join(lacp_hex[i:i + 4] for i in range(0, 12, 4))
                m["es_number"] = k
                m["es_system_mac"] = ".".join(lacp_hex[i:i + 4] for i in range(0, 12, 4))
                pair["esi"] = m["esi"]
            else:  # mlag / vpc
                m["domain"] = str(k)
                m["role_priority"] = 10 * (pos + 1)
                m["vip"] = vip
                m["peer_link_po"] = vp["peer_link_po"]
                m["peer_link_ports"] = list(vp["peer_link_ports"])
                m["keepalive_port"] = vp["keepalive_port"]
                m["peer_local"] = f"{int_to_ip(pnet + pos)}/31"
                m["peer_local_ip"] = int_to_ip(pnet + pos)
                m["peer_remote"] = int_to_ip(pnet + 1 - pos)
                m["l3_local"] = f"{int_to_ip(pnet + 2 + pos)}/31"
                m["l3_remote"] = int_to_ip(pnet + 3 - pos)
                if vendor == "arista":  # EOS MLAG: both peers source VXLAN from one shared VTEP IP
                    me["vtep_ip"] = vip
                pair["vip"] = vip
                pair["peer_subnet"] = f"{int_to_ip(pnet)}/31"
                pair["l3_subnet"] = f"{int_to_ip(pnet + 2)}/31"
        pairs.append(pair)

    macs = mac_formats(p["anycast_mac"])

    plan = {
        "blocks": [
            {"name": "Router-ID loopbacks (Loopback0)", "prefix": f"{int_to_ip(blocks['loopback0'])}/{qlen}"},
            {"name": "VTEP loopbacks (Loopback1)", "prefix": f"{int_to_ip(blocks['loopback1'])}/{qlen}"},
            {"name": "Point-to-point /31s", "prefix": f"{int_to_ip(blocks['p2p'])}/{qlen}"},
            {"name": "Tenant subnets", "prefix": f"{int_to_ip(blocks['tenant'])}/{qlen}"},
        ],
        "links": links,
        "pairs": pairs,
    }

    if multicast:
        plan["blocks"].append({"name": "Anycast RP (spines)", "prefix": f"{rp_address}/32"})
        plan["blocks"].append({"name": "BUM multicast groups", "prefix": mcast_range})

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
            "irb_mode": modes["irb_mode"],
            "bum_mode": modes["bum_mode"],
            "mh_mode": mh,
        },
        "mh_mode": mh,
        "mh_esi": mh == "esi",
        "mh_mlag": mh == "mlag",
        "mh_label": vp["mlag_term"] if mh == "mlag" else MODES["mh_mode"][mh],
        "symmetric": symmetric,
        "multicast": multicast,
        "irb_label": MODES["irb_mode"][modes["irb_mode"]],
        "bum_label": MODES["bum_mode"][modes["bum_mode"]],
        "rp_address": rp_address,
        "mcast_range": mcast_range,
        "spine_asn": asn_base,
        "anycast_mac": macs["colon"],
        "anycast_mac_dotted": macs["dotted"],
        "max_paths": max(n_sp, 2),
        "vrfs": vrfs,
        "vlans": all_vlans,
        "vlan_list": ",".join(str(v["id"]) for v in all_vlans),
        "spines": spines,
        "leaves": leaves,
        "devices": spines + leaves,
        "plan": plan,
    }
