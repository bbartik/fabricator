// In-browser config generator: form -> FabricModel -> Nunjucks -> configs.
(function () {
  "use strict";
  const form = document.getElementById("gen-form");
  const errBox = document.getElementById("gen-error");
  const result = document.getElementById("gen-result");
  const devTabs = document.getElementById("dev-tabs");
  const cfgOut = document.getElementById("cfg-out");
  const renderer = FabricRender.makeRenderer(nunjucks, window.FAB_TEMPLATES);
  const FIELDS = ["vendor", "irb_mode", "bum_mode", "mh_mode", "asn_base", "supernet", "spines", "leaves", "vrfs",
    "tenant_prefix", "anycast_mac", "mcast_range"];
  const RADIOS = ["vendor", "irb_mode", "bum_mode", "mh_mode"];

  let current = { fabric: null, configs: {}, device: null };

  // "TENANT-A: 10 WEB, 20 APP" per line
  function parseVrfs(text) {
    const vrfs = [];
    text.split("\n").map((l) => l.trim()).filter(Boolean).forEach((line, n) => {
      const m = line.match(/^([^:]+):(.*)$/);
      if (!m) throw new FabricModel.FabricError(`VRF line ${n + 1}: expected "NAME: vlan name, vlan name"`);
      const vlans = m[2].split(",").map((s) => s.trim()).filter(Boolean).map((item) => {
        const parts = item.split(/\s+/);
        return { id: parts[0], name: parts.slice(1).join(" ") || null };
      });
      if (!vlans.length) throw new FabricModel.FabricError(`VRF ${m[1].trim()} has no VLANs`);
      vrfs.push({ name: m[1].trim(), vlans });
    });
    return vrfs;
  }

  function readForm() {
    const fd = new FormData(form);
    return {
      vendor: fd.get("vendor"),
      params: {
        asn_base: fd.get("asn_base"),
        supernet: fd.get("supernet"),
        spines: fd.get("spines"),
        leaves: fd.get("leaves"),
        tenant_prefix: fd.get("tenant_prefix"),
        anycast_mac: fd.get("anycast_mac"),
        irb_mode: fd.get("irb_mode"),
        bum_mode: fd.get("bum_mode"),
        mh_mode: fd.get("mh_mode"),
        mcast_range: fd.get("mcast_range"),
        vrfs: parseVrfs(fd.get("vrfs")),
      },
    };
  }

  function syncUrl() {
    const q = new URLSearchParams();
    const fd = new FormData(form);
    FIELDS.forEach((k) => q.set(k, fd.get(k)));
    history.replaceState(null, "", "?" + q.toString());
  }

  function loadUrl() {
    const q = new URLSearchParams(location.search);
    FIELDS.forEach((k) => {
      if (!q.has(k)) return;
      if (RADIOS.includes(k)) {
        const r = form.querySelector(`input[name=${k}][value="${CSS.escape(q.get(k))}"]`);
        if (r) r.checked = true;
      } else if (form.elements[k]) {
        form.elements[k].value = q.get(k);
      }
    });
  }

  // Grey out options the selected vendor doesn't implement; fall back to a supported one.
  function applySupport() {
    const vendor = new FormData(form).get("vendor");
    const sup = FabricModel.VENDORS[vendor].supports;
    const notes = [];
    document.getElementById("mlag-term").textContent =
      vendor === "juniper" ? "MLAG/vPC" : FabricModel.VENDORS[vendor].mlag_term;
    for (const key of ["irb_mode", "bum_mode", "mh_mode"]) {
      const radios = Array.from(form.querySelectorAll(`input[name=${key}]`));
      radios.forEach((r) => {
        const ok = sup[key].includes(r.value);
        r.disabled = !ok;
        r.parentElement.title = ok ? "" : FabricModel.UNSUPPORTED[`${vendor}|${key}|${r.value}`];
        if (!ok && r.checked) {
          radios.find((x) => sup[key].includes(x.value)).checked = true;
          notes.push(FabricModel.UNSUPPORTED[`${vendor}|${key}|${r.value}`]);
        }
      });
      const blocked = radios.filter((r) => r.disabled).map((r) => FabricModel.UNSUPPORTED[`${vendor}|${key}|${r.value}`]);
      if (!notes.length && blocked.length) notes.push(...blocked);
    }
    const note = document.getElementById("opt-note");
    note.textContent = notes.join(" ");
    note.hidden = !notes.length;
    document.getElementById("mcast-field").hidden = new FormData(form).get("bum_mode") !== "multicast";
  }

  function esc(s) {
    return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  function table(headers, rows) {
    return `<table class="data"><thead><tr>${headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>` +
      `<tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
  }

  function renderStats(f) {
    const S = f.spines.length, L = f.leaves.length;
    const stats = [
      ["Devices", `${S + L}`, `${S} spines · ${L} leaves`],
      ["Fabric links", `${S * L}`, "/31 point-to-point"],
      ["BGP sessions / spine", `${2 * L}`, `${L} underlay + ${L} EVPN`],
      ["BGP sessions / leaf", `${2 * S}`, `${S} underlay + ${S} EVPN`],
      ["Spine failure", `−${(100 / S).toFixed(S === 3 ? 1 : 0)}%`, S === 1 ? "single spine: no redundancy" : "bisection bandwidth lost"],
      ["VNIs", `${f.vlans.length + (f.symmetric ? f.vrfs.length : 0)}`,
        `${f.vlans.length} L2 · ${f.symmetric ? f.vrfs.length : 0} L3`],
      ["Overlay", f.symmetric ? "SYM" : "ASYM", f.irb_label],
      ["BUM", f.multicast ? "PIM" : "IR", f.multicast ? `anycast RP ${f.rp_address}` : "head-end via EVPN type-3"],
      ["Hosts", f.mh_mode === "none" ? "SINGLE" : f.mh_esi ? "ESI" : f.mh_label.toUpperCase(),
        f.mh_mode === "none" ? "single-homed" : `${f.plan.pairs.length} leaf pairs`],
    ];
    document.getElementById("gen-stats").innerHTML = stats.map(([k, v, s]) =>
      `<div class="stat${k === "Spine failure" && S === 1 ? " warn" : ""}"><span class="stat-k">${esc(k)}</span>` +
      `<span class="stat-v">${esc(v)}</span><span class="stat-s">${esc(s)}</span></div>`).join("");
  }

  function pairsTable(f) {
    if (!f.plan.pairs.length) return "";
    if (f.mh_esi) {
      return `<h3>Leaf pairs · ESI</h3>` + table(["Pair", "Leaves", "Host LAG", "ESI", "LACP system-id"],
        f.plan.pairs.map((p) => {
          const m = f.leaves[2 * p.index - 2].mh;
          return [p.index, `${p.a} + ${p.b}`, m.host_lag, p.esi, m.lacp_system_id];
        }));
    }
    const peerCol = f.vendor === "cisco" ? "Keepalive /31" : "Peer-address /31";
    return `<h3>Leaf pairs · ${esc(f.mh_label)}</h3>` + table(["Pair", "Leaves", "ASN", "Shared VTEP (VIP)", peerCol, "iBGP backup /31"],
      f.plan.pairs.map((p) => [p.index, `${p.a} + ${p.b}`, f.leaves[2 * p.index - 2].asn, p.vip, p.peer_subnet, p.l3_subnet]));
  }

  function renderPlan(f) {
    const blocks = table(["Block", "Prefix"], f.plan.blocks.map((b) => [b.name, b.prefix]));
    const devs = table(["Device", "Role", "ASN", "Loopback0", "VTEP"],
      f.devices.map((d) => [d.name, d.role, d.asn, d.router_id, d.vtep_ip || "—"]));
    const links = table(["Spine", "Interface", "IP", "Leaf", "Interface", "IP", "Subnet"],
      f.plan.links.map((l) => [l.a, l.a_if, l.a_ip, l.b, l.b_if, l.b_ip, l.subnet]));
    const tHead = ["VRF", "L3VNI", "VLAN", "Name", "L2VNI", "Subnet", "Anycast GW"];
    if (f.multicast) tHead.push("BUM group");
    const tenants = table(tHead, f.vrfs.flatMap((vrf) => vrf.vlans.map((v) => {
      const row = [vrf.name, f.symmetric ? vrf.l3vni : "—", v.id, v.name, v.vni, v.subnet, v.gateway];
      if (f.multicast) row.push(v.mcast_group);
      return row;
    })));
    document.getElementById("plan-out").innerHTML =
      `<h3>Supernet split</h3>${blocks}<h3>Devices</h3>${devs}${pairsTable(f)}<h3>Tenants</h3>${tenants}<h3>Fabric links</h3>${links}` +
      `<p class="muted small">Anycast gateway MAC ${esc(f.anycast_mac)} on every leaf.</p>`;
  }

  function showDevice(name) {
    current.device = name;
    cfgOut.textContent = current.configs[name];
    devTabs.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.dev === name));
  }

  function renderDevTabs(f) {
    devTabs.innerHTML = f.devices.map((d) => `<button type="button" class="tab" data-dev="${esc(d.name)}">${esc(d.name)}</button>`).join("");
    const keep = current.device && current.configs[current.device] ? current.device : f.devices[0].name;
    showDevice(keep);
  }

  function generate() {
    try {
      applySupport();
      const { vendor, params } = readForm();
      const fabric = FabricModel.buildFabric(params, vendor);
      const configs = renderer.renderFabric(fabric);
      current.fabric = fabric;
      current.configs = configs;
      errBox.hidden = true;
      result.classList.remove("stale");
      renderStats(fabric);
      Diagram.draw(document.getElementById("diagram"), fabric);
      renderPlan(fabric);
      renderDevTabs(fabric);
      syncUrl();
    } catch (e) {
      errBox.textContent = e instanceof FabricModel.FabricError ? e.message : `Unexpected error: ${e.message}`;
      errBox.hidden = false;
      result.classList.add("stale");
      if (!(e instanceof FabricModel.FabricError)) console.error(e);
    }
  }

  function download(filename, text) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    a.download = filename;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  devTabs.addEventListener("click", (e) => {
    const t = e.target.closest("[data-dev]");
    if (t) showDevice(t.dataset.dev);
  });
  document.getElementById("copy-cfg").addEventListener("click", (e) => {
    navigator.clipboard.writeText(cfgOut.textContent).then(() => {
      e.target.textContent = "Copied";
      setTimeout(() => (e.target.textContent = "Copy"), 1200);
    });
  });
  document.getElementById("dl-cfg").addEventListener("click", () => {
    const ext = current.fabric.vendor === "juniper" ? "set" : "cfg";
    download(`${current.device}.${ext}`, current.configs[current.device]);
  });
  document.getElementById("dl-all").addEventListener("click", () => {
    const f = current.fabric;
    const sep = f.vendor === "juniper" ? "#" : "!";
    const body = f.devices.map((d) => `${sep}${"=".repeat(70)}\n${sep} ${d.name}\n${sep}${"=".repeat(70)}\n${current.configs[d.name]}`).join("\n");
    download(`fabric-${f.vendor}-${f.params.supernet.replace(/[./]/g, "_")}.txt`, body);
  });

  let timer;
  form.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(generate, 250);
  });
  form.addEventListener("submit", (e) => e.preventDefault());

  loadUrl();
  applySupport();
  generate();
})();
