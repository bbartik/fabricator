# Fabricator

Advanced network designs (data center fabrics, EVPN-VXLAN, MPLS, multi-site DCI) across **Arista, Cisco and Juniper**, indexed by vendor *and* by technology, with an in-browser config generator.

**Site:** https://bbartik.github.io/fabricator/

## What's here

| Design | Status | Vendors |
|---|---|---|
| 3-Stage EVPN-VXLAN Fabric (eBGP underlay, anycast GW; symmetric or asymmetric IRB; ingress replication or PIM underlay multicast with anycast RP; single-homed, ESI or MLAG/vPC hosts) | published + generator | EOS · NX-OS · Junos |
| 5-Stage EVPN-VXLAN with Super-Spine | planned | |
| EVPN Multi-Site DCI | planned | |
| SR-MPLS Core with L3VPN | planned | |

## How it works

Every design is a YAML file in `designs/`. A Python build turns those into a static site:

```
designs/*.yaml            design content + tech tags (indexed via designs/_taxonomy.yaml)
fabricator/model.py       vendor-neutral fabric model: carves the supernet, ASNs, links, VNIs
templates/configs/<vendor>/<role>.j2   device config templates (Jinja2, Nunjucks-compatible)
templates/site/           page templates
static/js/model.js        browser port of model.py
static/js/render.js       Nunjucks renderer (same options as the Jinja2 env)
```

The generator page runs **the same templates** in the browser through Nunjucks, and `static/js/model.js` is a port of `model.py`. `tests/test_parity.py` renders a set of inputs through both stacks and fails if a single byte differs, so the design pages and the generator can't drift apart.

### Addressing

One supernet (≥ /22) is split into four equal blocks: Loopback0 (router-ID), Loopback1 (VTEP), /31 links, tenant subnets. Spines share the base ASN; leaf *n* gets base + *n*. L2VNI = 10000 + VLAN, L3VNI = 50001 upward per VRF, RTs are explicit `VNI:VNI`.

### Options and vendor support (3-stage)

| Option | EOS | NX-OS | Junos |
|---|---|---|---|
| Symmetric IRB (default) | ✓ | ✓ | ✓ (`irb-symmetric-routing`, 21.x+) |
| Asymmetric IRB | ✓ | — symmetric only | ✓ |
| Ingress replication (default) | ✓ | ✓ | ✓ |
| Underlay multicast, anycast RP | ✓ | ✓ | — IR only for EVPN-VXLAN on QFX |
| Single-homed hosts (default) | ✓ | ✓ | ✓ |
| EVPN ESI multihoming (all-active) | ✓ | ✓ (`evpn esi multihoming`, check caveats) | ✓ ESI-LAG |
| MLAG / vPC (shared anycast VTEP, iBGP backup over peer-link) | ✓ MLAG | ✓ vPC | — ESI-LAG only |

Support lives in `VENDORS[...]["supports"]` in the model; the generator greys out unsupported choices and the matrix marks them.

## Develop

```bash
pip install -r requirements.txt
npm install                         # only for the parity test
python -m pytest
python -m fabricator.build --serve  # http://localhost:8000
```

Pushing to `main` runs the tests and deploys `_site/` to GitHub Pages (Settings → Pages → Source: **GitHub Actions**).

## Adding a design

1. Add `designs/<id>.yaml`. Use tags from `_taxonomy.yaml` (add new ones there).
2. `status: planned` puts it on the matrix as a roadmap item; `published` renders the full page.
3. To get configs, add a model and `templates/configs/<vendor>/` templates, then extend the parity cases.

## Caveats

Generated configs are lab-grade starting points. They're checked for structure and internal consistency, not yet booted on real images. Planned validation: Batfish in CI and containerlab topologies (cEOS / N9Kv / vJunos-switch).
