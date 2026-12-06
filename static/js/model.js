// Port of fabricator/model.py. Keep the two in lockstep:
// tests/test_parity.py renders the same inputs through both and diffs them.
(function (root) {
  "use strict";

  const VENDORS = {
    arista: { name: "Arista", os: "EOS", leaf_uplink: "Ethernet{n}", leaf_uplink_base: 49,
      spine_downlink: "Ethernet{n}", spine_downlink_base: 1, host_port: "Ethernet1" },
    cisco: { name: "Cisco", os: "NX-OS", leaf_uplink: "Ethernet1/{n}", leaf_uplink_base: 49,
      spine_downlink: "Ethernet1/{n}", spine_downlink_base: 1, host_port: "Ethernet1/1" },
    juniper: { name: "Juniper", os: "Junos", leaf_uplink: "et-0/0/{n}", leaf_uplink_base: 48,
      spine_downlink: "et-0/0/{n}", spine_downlink_base: 0, host_port: "xe-0/0/0" },
  };

  const LIMITS = { spines: [1, 8], leaves: [1, 64], max_supernet_prefix: 22 };

  const DEFAULTS = {
    asn_base: 65000,
    supernet: "10.0.0.0/16",
    spines: 2,
    leaves: 4,
    tenant_prefix: 24,
    anycast_mac: "02:1c:73:00:00:01",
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
    if (nSp + nLf + 1 > qsize) throw new FabricError("Supernet too small for router-id loopbacks");
    if (2 * nSp * nLf > qsize) throw new FabricError("Supernet too small for point-to-point links");
    if (tprefix < 8 || tprefix > 30 || tprefix < qlen) {
      throw new FabricError(`Tenant subnet prefix must be between /${Math.max(8, qlen)} and /30`);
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
        tIndex += 1;
        vlans.push({
          id: vid,
          name: cleanName(v.name || `VLAN${vid}`),
          vni: 10000 + vid,
          subnet: `${intToIp(net)}/${tprefix}`,
          gateway: intToIp(net + 1),
          gateway_cidr: `${intToIp(net + 1)}/${tprefix}`,
          rt: `${10000 + vid}:${10000 + vid}`,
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
      leaves.push({ name: `leaf${j + 1}`, role: "leaf", index: j, asn: asnBase + 1 + j,
        router_id: intToIp(blocks.loopback0 + 1 + nSp + j),
        vtep_ip: intToIp(blocks.loopback1 + 1 + j),
        interfaces: [], underlay_peers: [], overlay_peers: [], host_port: vp.host_port });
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

    const macs = macFormats(p.anycast_mac);

    const plan = {
      blocks: [
        { name: "Router-ID loopbacks (Loopback0)", prefix: `${intToIp(blocks.loopback0)}/${qlen}` },
        { name: "VTEP loopbacks (Loopback1)", prefix: `${intToIp(blocks.loopback1)}/${qlen}` },
        { name: "Point-to-point /31s", prefix: `${intToIp(blocks.p2p)}/${qlen}` },
        { name: "Tenant subnets", prefix: `${intToIp(blocks.tenant)}/${qlen}` },
      ],
      links,
    };

    return {
      vendor, vendor_name: vp.name, os: vp.os,
      params: { asn_base: asnBase, supernet: `${intToIp(base)}/${plen}`, spines: nSp, leaves: nLf,
        tenant_prefix: tprefix },
      spine_asn: asnBase,
      anycast_mac: macs.colon,
      anycast_mac_dotted: macs.dotted,
      max_paths: Math.max(nSp, 2),
      vrfs, vlans: allVlans, spines, leaves, devices: spines.concat(leaves), plan,
    };
  }

  const api = { VENDORS, DEFAULTS, LIMITS, FabricError, buildFabric };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.FabricModel = api;
})(typeof window !== "undefined" ? window : globalThis);
