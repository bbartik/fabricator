// Draws a leaf/spine fabric as SVG from a FabricModel result.
(function (root) {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";

  function el(tag, attrs, text) {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, v);
    if (text !== undefined) n.textContent = text;
    return n;
  }

  function draw(container, fabric) {
    const S = fabric.spines.length, L = fabric.leaves.length;
    const compact = L > 12;
    const nodeW = compact ? 64 : 132, nodeH = compact ? 34 : 58;
    const gap = compact ? 10 : 22;
    const width = Math.max(S, L) * (nodeW + gap) + 40;
    const height = compact ? 272 : 322;
    const ySp = 20, yLf = height - nodeH - 44;

    const svg = el("svg", { viewBox: `0 0 ${width} ${height}`, role: "img",
      "aria-label": `${S} spine by ${L} leaf ${fabric.vendor_name} fabric` });
    const xOf = (i, n) => (width - n * (nodeW + gap) + gap) / 2 + i * (nodeW + gap);

    const links = el("g", { class: "d-links" });
    fabric.spines.forEach((sp, i) => {
      fabric.leaves.forEach((lf, j) => {
        links.appendChild(el("line", {
          x1: xOf(i, S) + nodeW / 2, y1: ySp + nodeH,
          x2: xOf(j, L) + nodeW / 2, y2: yLf,
        }));
      });
    });
    svg.appendChild(links);

    function node(d, x, y, cls) {
      const g = el("g", { class: `d-node ${cls}` });
      g.appendChild(el("rect", { x, y, width: nodeW, height: nodeH, rx: 6 }));
      g.appendChild(el("text", { x: x + nodeW / 2, y: y + (compact ? 21 : 20), class: "d-name" }, d.name));
      if (!compact) {
        g.appendChild(el("text", { x: x + nodeW / 2, y: y + 36, class: "d-sub" }, `AS ${d.asn}`));
        g.appendChild(el("text", { x: x + nodeW / 2, y: y + 50, class: "d-sub" },
          d.vtep_ip ? `vtep ${d.vtep_ip}` : d.router_id));
      }
      const title = el("title", {}, `${d.name}  AS ${d.asn}  lo0 ${d.router_id}` +
        (d.vtep_ip ? `  vtep ${d.vtep_ip}` : ""));
      g.appendChild(title);
      return g;
    }
    fabric.spines.forEach((sp, i) => svg.appendChild(node(sp, xOf(i, S), ySp, "spine")));
    fabric.leaves.forEach((lf, j) => svg.appendChild(node(lf, xOf(j, L), yLf, "leaf")));

    svg.appendChild(el("text", { x: width / 2, y: height - 12, class: "d-legend" },
      "lines: eBGP underlay on /31s · EVPN overlay runs loopback ↔ loopback over them"));

    container.replaceChildren(svg);
    container.style.setProperty("--diagram-min", Math.min(width, 1200) + "px");
  }

  root.Diagram = { draw };
})(window);
