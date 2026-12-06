// Port of fabricator/model.py. Keep the two in lockstep:
// tests/test_parity.py renders the same inputs through both and diffs them.
(function (root) {
  "use strict";

  const VENDORS = {
    arista: { name: "Arista", os: "EOS", leaf_uplink: "Ethernet{n}", leaf_uplink_base: 49,
      spine_downlink: "Ethernet{n}", spine_downlink_base: 1, host_port: "Ethernet1",
      lag: "Port-Channel{n}", peer_link_po: "Port-Channel1000", peer_link_ports: ["Ethernet47", "Ethernet48"],
      keepalive_port: "", mlag_term: "MLAG",
      supports: { irb_mode: ["symmetric", "asymmetric"], bum_mode: ["ingress", "multicast"],
        mh_mode: ["none", "esi", "mlag"] } },
    cisco: { name: "Cisco", os: "NX-OS", leaf_uplink: "Ethernet1/{n}", leaf_uplink_base: 49,
      spine_downlink: "Ethernet1/{n}", spine_downlink_base: 1, host_port: "Ethernet1/1",
      lag: "port-channel{n}", peer_link_po: "port-channel500", peer_link_ports: ["Ethernet1/47", "Ethernet1/48"],
      keepalive_port: "Ethernet1/46", mlag_term: "vPC",
      supports: { irb_mode: ["symmetric"], bum_mode: ["ingress", "multicast"], mh_mode: ["none", "esi", "mlag"] } },
    juniper: { name: "Juniper", os: "Junos", leaf_uplink: "et-0/0/{n}", leaf_uplink_base: 48,
      spine_downlink: "et-0/0/{n}", spine_downlink_base: 0, host_port: "xe-0/0/0",
      lag: "ae{n}", peer_link_po: "", peer_link_ports: [], keepalive_port: "", mlag_term: "MC-LAG",
      supports: { irb_mode: ["symmetric", "asymmetric"], bum_mode: ["ingress"], mh_mode: ["none", "esi"] } },
  };

  const UNSUPPORTED = {
    "cisco|irb_mode|asymmetric":
      "NX-OS VXLAN EVPN implements symmetric IRB only; asymmetric IRB is not an option on Nexus 9000.",
    "juniper|bum_mode|multicast":
      "Junos EVPN-VXLAN on QFX floods BUM with ingress replication; PIM underlay multicast is " +
      "used for static (non-EVPN) VXLAN. Use ingress replication for this design.",
    "juniper|mh_mode|mlag":
      "Junos multihomes EVPN-VXLAN hosts with ESI-LAG; MC-LAG is not combined with an " +
      "EVPN-VXLAN fabric. Use ESI multihoming.",
  };

  const MODES = {
    irb_mode: { symmetric: "Symmetric IRB", asymmetric: "Asymmetric IRB" },
    bum_mode: { ingress: "Ingress replication", multicast: "Underlay multicast (PIM ASM)" },
    mh_mode: { none: "Single-homed hosts", esi: "EVPN ESI multihoming", mlag: "MLAG / vPC" },
  };

  function mhEmpty() {
    return { pair: 0, peer: "", host_lag: "", lag_id: 0,
      esi: "", es_rt: "", lacp_system_id: "", es_number: 0, es_system_mac: "",
      domain: "", role_priority: 0, vip: "",
      peer_link_po: "", peer_link_ports: [], keepalive_port: "",
      peer_local: "", peer_local_ip: "", peer_remote: "", l3_local: "", l3_remote: "" };
  }
  function hex4(k) { return k.toString(16).padStart(4, "0"); }
  function groups(str, size, sep, start, end) {
    const out = [];
    for (let i = start || 0; i < (end || str.length); i += size) out.push(str.slice(i, i + size));
    return out.join(sep);
  }

  const LIMITS = { spines: [1, 8], leaves: [1, 64], max_supernet_prefix: 22 };

  const DEFAULTS = {
    asn_base: 65000,
    supernet: "10.0.0.0/16",
    spines: 2,
    leaves: 4,
    tenant_prefix: 24,
    anycast_mac: "02:1c:73:00:00:01",
    irb_mode: "symmetric",
    bum_mode: "ingress",
    mh_mode: "none",
    mcast_range: "239.1.0.0/16",
    vrfs: [{ name: "TENANT-A", vlans: [{ id: 10, name: "WEB" }, { id: 20, name: "APP" }] }],
  };

  class FabricError extends Error {}

  function toInt(value, label) {
    const text = String(value).trim();
    if (!/^[0-9]{1,10}$/.test(text)) {
      throw new FabricError(`${label} must be a whole number (got '${value}')`);
    }
    return parseInt(text, 10);
  }

  function cleanName(value) {
    return String(value).trim().toUpperCase().replace(/[^A-Z0-9_-]/g, "-").slice(0, 32);
  }

  function ipToInt(ip) {
    const parts = String(ip).trim().split(".");
    if (parts.length !== 4) throw new FabricError(`Invalid IPv4 address: ${ip}`);
    let n = 0;
    for (const p of parts) {
      if (!/^[0-9]{1,3}$/.test(p) || parseInt(p, 10) > 255) {
        throw new FabricError(`Invalid IPv4 address: ${ip}`);
      }
      n = n * 256 + parseInt(p, 10);
    }
    return n;
  }

  function intToIp(n) {
    return [24, 16, 8, 0].map((s) => Math.floor(n / 2 ** s) % 256).join(".");
  }

  function parsePrefix(cidr) {
    if (!String(cidr).includes("/")) {
      throw new FabricError(`Supernet must be in CIDR form, e.g. 10.0.0.0/16 (got ${cidr})`);
    }
    const [ip, plen] = String(cidr).trim().split("/", 2);
    if (!/^[0-9]{1,2}$/.test(plen) || parseInt(plen, 10) > 32) {
      throw new FabricError(`Invalid prefix length in ${cidr}`);
    }
    const plenI = parseInt(plen, 10);
    const base = ipToInt(ip);
    const size = 2 ** (32 - plenI);
    const net = base - (base % size);
    if (net !== base) {
      throw new FabricError(`${cidr} has host bits set; did you mean ${intToIp(net)}/${plenI}?`);
    }
    return [base, plenI];
  }

  function macFormats(mac) {
    const hexs = String(mac).trim().toLowerCase().replace(/[:.\-]/g, "");
    if (!/^[0-9a-f]{12}$/.test(hexs)) throw new FabricError(`Invalid MAC address: ${mac}`);
    const chunk = (n) => hexs.match(new RegExp(`.{${n}}`, "g"));
    return { colon: chunk(2).join(":"), dotted: chunk(4).join(".") };
  }

  function fmt(pattern, n) {
    return pattern.replace("{n}", String(n));
  }

  function buildFabric(params, vendor) {
    if (!(vendor in VENDORS)) throw new FabricError(`Unknown vendor: ${vendor}`);
    const vp = VENDORS[vendor];
    const p = Object.assign({}, DEFAULTS);
    for (const [k, v] of Object.entries(params || {})) if (v !== null && v !== undefined) p[k] = v;

    const modes = {};
    for (const [key, choices] of Object.entries(MODES)) {
      const val = String(p[key]).trim().toLowerCase();
      if (!(val in choices)) throw new FabricError(`${key} must be one of: ${Object.keys(choices).join(", ")}`);
      if (!vp.supports[key].includes(val)) throw new FabricError(UNSUPPORTED[`${vendor}|${key}|${val}`]);
      modes[key] = val;
    }
    const symmetric = modes.irb_mode === "symmetric";
    const multicast = modes.bum_mode === "multicast";
    const mh = modes.mh_mode;

    const asnBase = toInt(p.asn_base, "Base ASN");
    const nSp = toInt(p.spines, "Spines");
    const nLf = toInt(p.leaves, "Leaves");
    const tprefix = toInt(p.tenant_prefix, "Tenant prefix");

    let [lo, hi] = LIMITS.spines;
    if (nSp < lo || nSp > hi) throw new FabricError(`Spines must be between ${lo} and ${hi}`);
    [lo, hi] = LIMITS.leaves;
    if (nLf < lo || nLf > hi) throw new FabricError(`Leaves must be between ${lo} and ${hi}`);
    if (asnBase < 1 || asnBase > 4294967294 - nLf - 1) throw new FabricError("Base ASN out of range");

    const [base, plen] = parsePrefix(p.supernet);
    if (plen > LIMITS.max_supernet_prefix) {
      throw new FabricError(`Supernet must be /${LIMITS.max_supernet_prefix} or larger (got /${plen})`);
    }

    const qsize = 2 ** (32 - plen - 2);
    const blocks = { loopback0: base, loopback1: base + qsize, p2p: base + 2 * qsize, tenant: base + 3 * qsize };
    const qlen = plen + 2;
    if (mh !== "none" && nLf % 2) {
      throw new FabricError("Multihoming pairs leaves, so the leaf count must be even");
    }
    const nPairs = mh !== "none" ? Math.floor(nLf / 2) : 0;
    if (nSp + nLf + 2 > qsize || nLf + nPairs + 1 > qsize) throw new FabricError("Supernet too small for router-id loopbacks");
    if (2 * nSp * nLf + (mh === "mlag" ? 4 * nPairs : 0) > qsize) throw new FabricError("Supernet too small for point-to-point links");
    if (tprefix < 8 || tprefix > 30 || tprefix < qlen) {
      throw new FabricError(`Tenant subnet prefix must be between /${Math.max(8, qlen)} and /30`);
    }

    let rpAddress = "", mcastRange = "", mbase = 0, msize = 0;
    if (multicast) {
      rpAddress = intToIp(blocks.loopback0 + qsize - 2);
      const [mb, mplen] = parsePrefix(String(p.mcast_range));
      mbase = mb;
      const first = Math.floor(mbase / 2 ** 24);
      if (first < 224 || first > 239 || first === 232 || mplen > 28 || mbase < ipToInt("224.0.1.0")) {
        throw new FabricError("Multicast range must be an ASM block inside 224.0.1.0-239.255.255.255 " +
          "(not 232/8 SSM), /28 or larger");
      }
      mcastRange = `${intToIp(mbase)}/${mplen}`;
      msize = 2 ** (32 - mplen);
    }

    const vrfsIn = p.vrfs;
    if (!vrfsIn || !vrfsIn.length) throw new FabricError("At least one VRF is required");
    const tsize = 2 ** (32 - tprefix);
    const seenVlans = new Set();
    const vrfs = [];
    let tIndex = 0;
    vrfsIn.forEach((vrf, vi) => {
      const name = String(vrf.name).trim().toUpperCase();
      if (!/^[A-Z0-9_-]{1,32}$/.test(name)) throw new FabricError(`Invalid VRF name: ${vrf.name}`);
      const l3vni = toInt(vrf.l3vni || 50001 + vi, "L3VNI");
      const l3vniVlan = toInt(vrf.l3vni_vlan || 3001 + vi, "L3VNI VLAN");
      if (l3vni < 13000 || l3vni > 65535) {
        throw new FabricError(`L3VNI ${l3vni} must be between 13000 and 65535`);
      }
      if (l3vniVlan < 3000 || l3vniVlan > 4094 || seenVlans.has(l3vniVlan)) {
        throw new FabricError(`L3VNI VLAN ${l3vniVlan} must be unique and between 3000 and 4094`);
      }
      seenVlans.add(l3vniVlan);
      const vlans = [];
      for (const v of vrf.vlans) {
        const vid = toInt(v.id, "VLAN ID");
        if (vid < 2 || vid > 2999) {
          throw new FabricError(`VLAN ${vid} out of range (2-2999; 3000+ reserved for L3VNI VLANs)`);
        }
        if (seenVlans.has(vid)) throw new FabricError(`VLAN ${vid} is defined twice`);
        seenVlans.add(vid);
        if ((tIndex + 1) * tsize > qsize) {
          throw new FabricError("Supernet too small for the tenant subnets requested");
        }
        const net = blocks.tenant + tIndex * tsize;
        let group = "";
        if (multicast) {
          if (tIndex + 2 > msize) throw new FabricError("Multicast range too small for one group per VNI");
          group = intToIp(mbase + 1 + tIndex);
        }
        tIndex += 1;
        vlans.push({
          id: vid,
          name: cleanName(v.name || `VLAN${vid}`),
          vni: 10000 + vid,
          subnet: `${intToIp(net)}/${tprefix}`,
          gateway: intToIp(net + 1),
          gateway_cidr: `${intToIp(net + 1)}/${tprefix}`,
          rt: `${10000 + vid}:${10000 + vid}`,
          mcast_group: group,
        });
      }
      vrfs.push({ name, l3vni, l3vni_vlan: l3vniVlan, rt: `${l3vni}:${l3vni}`, vlans });
    });
    const allVlans = vrfs.flatMap((v) => v.vlans);

    const spines = [];
    for (let i = 0; i < nSp; i++) {
      spines.push({ name: `spine${i + 1}`, role: "spine", index: i, asn: asnBase,
        router_id: intToIp(blocks.loopback0 + 1 + i),
        interfaces: [], underlay_peers: [], overlay_peers: [] });
    }
    const leaves = [];
    for (let j = 0; j < nLf; j++) {
      leaves.push({ name: `leaf${j + 1}`, role: "leaf", index: j,
        asn: asnBase + 1 + (mh === "mlag" ? Math.floor(j / 2) : j),
        router_id: intToIp(blocks.loopback0 + 1 + nSp + j),
        vtep_ip: intToIp(blocks.loopback1 + 1 + j),
        interfaces: [], underlay_peers: [], overlay_peers: [], host_port: vp.host_port, mh: mhEmpty() });
    }

    const links = [];
    leaves.forEach((lf, j) => {
      spines.forEach((sp, i) => {
        const k = j * nSp + i;
        const net = blocks.p2p + 2 * k;
        const spIp = intToIp(net), lfIp = intToIp(net + 1);
        const spIf = fmt(vp.spine_downlink, vp.spine_downlink_base + j);
        const lfIf = fmt(vp.leaf_uplink, vp.leaf_uplink_base + i);
        links.push({ a: sp.name, a_if: spIf, a_ip: spIp, b: lf.name, b_if: lfIf, b_ip: lfIp,
          subnet: `${intToIp(net)}/31` });
        sp.interfaces.push({ name: spIf, ip: `${spIp}/31`, description: `to ${lf.name} ${lfIf}` });
        lf.interfaces.push({ name: lfIf, ip: `${lfIp}/31`, description: `to ${sp.name} ${spIf}` });
        sp.underlay_peers.push({ ip: lfIp, asn: lf.asn, name: lf.name });
        lf.underlay_peers.push({ ip: spIp, asn: sp.asn, name: sp.name });
      });
      for (const sp of spines) {
        sp.overlay_peers.push({ ip: lf.router_id, asn: lf.asn, name: lf.name });
        lf.overlay_peers.push({ ip: sp.router_id, asn: sp.asn, name: sp.name });
      }
    });

    const pairs = [];
    for (let k = 1; k <= nPairs; k++) {
      const a = leaves[2 * k - 2], b = leaves[2 * k - 1];
      const hex20 = "000000000000" + hex4(k) + "0001";
      const lacpHex = "02000000" + hex4(k);
      const vip = intToIp(blocks.loopback1 + 1 + nLf + (k - 1));
      const pnet = blocks.p2p + 2 * nSp * nLf + 4 * (k - 1);
      const pair = { index: k, a: a.name, b: b.name, esi: "", vip: "", peer_subnet: "", l3_subnet: "" };
      [[a, b], [b, a]].forEach(([me, other], pos) => {
        const m = me.mh;
        m.pair = k;
        m.peer = other.name;
        m.lag_id = 1;
        m.host_lag = fmt(vp.lag, vendor !== "juniper" ? 1 : 0);
        if (mh === "esi") {
          m.esi = vendor === "juniper" ? groups(hex20, 2, ":") : groups(hex20, 4, ":");
          m.es_rt = groups(hex20, 2, ":", 8, 20);
          m.lacp_system_id = vendor === "juniper" ? groups(lacpHex, 2, ":") : groups(lacpHex, 4, ".");
          m.es_number = k;
          m.es_system_mac = groups(lacpHex, 4, ".");
          pair.esi = m.esi;
        } else {
          m.domain = String(k);
          m.role_priority = 10 * (pos + 1);
          m.vip = vip;
          m.peer_link_po = vp.peer_link_po;
          m.peer_link_ports = vp.peer_link_ports.slice();
          m.keepalive_port = vp.keepalive_port;
          m.peer_local = `${intToIp(pnet + pos)}/31`;
          m.peer_local_ip = intToIp(pnet + pos);
          m.peer_remote = intToIp(pnet + 1 - pos);
          m.l3_local = `${intToIp(pnet + 2 + pos)}/31`;
          m.l3_remote = intToIp(pnet + 3 - pos);
          if (vendor === "arista") me.vtep_ip = vip;
          pair.vip = vip;
          pair.peer_subnet = `${intToIp(pnet)}/31`;
          pair.l3_subnet = `${intToIp(pnet + 2)}/31`;
        }
      });
      pairs.push(pair);
    }

    const macs = macFormats(p.anycast_mac);

    const plan = {
      blocks: [
        { name: "Router-ID loopbacks (Loopback0)", prefix: `${intToIp(blocks.loopback0)}/${qlen}` },
        { name: "VTEP loopbacks (Loopback1)", prefix: `${intToIp(blocks.loopback1)}/${qlen}` },
        { name: "Point-to-point /31s", prefix: `${intToIp(blocks.p2p)}/${qlen}` },
        { name: "Tenant subnets", prefix: `${intToIp(blocks.tenant)}/${qlen}` },
      ],
      links,
      pairs,
    };

    if (multicast) {
      plan.blocks.push({ name: "Anycast RP (spines)", prefix: `${rpAddress}/32` });
      plan.blocks.push({ name: "BUM multicast groups", prefix: mcastRange });
    }

    return {
      vendor, vendor_name: vp.name, os: vp.os,
      params: { asn_base: asnBase, supernet: `${intToIp(base)}/${plen}`, spines: nSp, leaves: nLf,
        tenant_prefix: tprefix, irb_mode: modes.irb_mode, bum_mode: modes.bum_mode,
        mh_mode: mh },
      mh_mode: mh,
      mh_esi: mh === "esi",
      mh_mlag: mh === "mlag",
      mh_label: mh === "mlag" ? vp.mlag_term : MODES.mh_mode[mh],
      symmetric, multicast,
      irb_label: MODES.irb_mode[modes.irb_mode],
      bum_label: MODES.bum_mode[modes.bum_mode],
      rp_address: rpAddress,
      mcast_range: mcastRange,
      spine_asn: asnBase,
      anycast_mac: macs.colon,
      anycast_mac_dotted: macs.dotted,
      max_paths: Math.max(nSp, 2),
      vrfs, vlans: allVlans, vlan_list: allVlans.map((v) => v.id).join(","), spines, leaves, devices: spines.concat(leaves), plan,
    };
  }

  const api = { VENDORS, DEFAULTS, LIMITS, MODES, UNSUPPORTED, FabricError, buildFabric };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.FabricModel = api;
})(typeof window !== "undefined" ? window : globalThis);
