"""The browser generator (model.js + Nunjucks) must match Python (model.py + Jinja2) exactly."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from fabricator.model import FabricError, build_fabric
from fabricator.render import render_device, template_sources

ROOT = Path(__file__).resolve().parent.parent

CASES = [
    {"params": {}, "vendor": v} for v in ("arista", "cisco", "juniper")
] + [
    {"params": {"asn_base": 4200000000, "supernet": "172.16.0.0/20", "spines": 4, "leaves": 12,
                "vrfs": [{"name": "prod", "vlans": [{"id": 100, "name": "db tier"}, {"id": 110}]},
                         {"name": "DEV", "l3vni": 50100, "vlans": [{"id": 200, "name": "lab"}]}]},
     "vendor": v} for v in ("arista", "cisco", "juniper")
] + [
    {"params": {"spines": 1, "leaves": 1, "supernet": "192.168.0.0/22", "tenant_prefix": 26}, "vendor": "cisco"},
    {"params": {"spines": 8, "leaves": 64, "supernet": "10.0.0.0/8"}, "vendor": "juniper"},
    # IRB / BUM option matrix, including unsupported vendor combinations
    *[{"params": {"irb_mode": irb, "bum_mode": bum, "spines": 3, "leaves": 5}, "vendor": v}
      for v in ("arista", "cisco", "juniper")
      for irb in ("symmetric", "asymmetric")
      for bum in ("ingress", "multicast")],
    # multihoming x IRB x BUM
    *[{"params": {"mh_mode": mh, "irb_mode": irb, "bum_mode": bum, "spines": 2, "leaves": 6}, "vendor": v}
      for v in ("arista", "cisco", "juniper")
      for mh in ("esi", "mlag")
      for irb in ("symmetric", "asymmetric")
      for bum in ("ingress", "multicast")],
    {"params": {"mh_mode": "esi", "leaves": 5}, "vendor": "arista"},
    {"params": {"mh_mode": "mlag", "spines": 8, "leaves": 64, "supernet": "10.0.0.0/20"}, "vendor": "arista"},
    {"params": {"mh_mode": "mlag", "spines": 8, "leaves": 64, "supernet": "10.0.0.0/8"}, "vendor": "cisco"},
    {"params": {"bum_mode": "multicast", "mcast_range": "232.1.0.0/16"}, "vendor": "arista"},
    {"params": {"bum_mode": "multicast", "mcast_range": "239.9.9.0/30"}, "vendor": "cisco"},
    {"params": {"bum_mode": "flood"}, "vendor": "arista"},
    # error cases must fail identically
    {"params": {"supernet": "10.0.0.1/16"}, "vendor": "arista"},
    {"params": {"supernet": "10.0.0.0/24"}, "vendor": "arista"},
    {"params": {"spines": 9}, "vendor": "arista"},
    {"params": {"asn_base": "abc"}, "vendor": "arista"},
    {"params": {"anycast_mac": "zz"}, "vendor": "arista"},
    {"params": {"vrfs": [{"name": "A", "vlans": [{"id": 10}, {"id": 10}]}]}, "vendor": "arista"},
    {"params": {"supernet": "10.0.0.0/22", "tenant_prefix": 24,
                "vrfs": [{"name": "A", "vlans": [{"id": 10}, {"id": 11}]}]}, "vendor": "arista"},
]


def python_side(case):
    try:
        fabric = build_fabric(case["params"], case["vendor"])
    except FabricError as e:
        return {"error": str(e)}
    return {"fabric": fabric, "configs": {d["name"]: render_device(fabric, d) for d in fabric["devices"]}}


@pytest.fixture(scope="module")
def js_results():
    if not shutil.which("node") or not (ROOT / "node_modules" / "nunjucks").exists():
        pytest.skip("node + nunjucks not installed (run `npm install`)")
    payload = json.dumps({"cases": CASES, "templates": template_sources()})
    proc = subprocess.run(["node", str(ROOT / "tests" / "parity.js")], input=payload,
                          capture_output=True, text=True, check=True, cwd=ROOT)
    return json.loads(proc.stdout)


@pytest.mark.parametrize("idx", range(len(CASES)))
def test_parity(js_results, idx):
    py = json.loads(json.dumps(python_side(CASES[idx])))
    js = js_results[idx]
    if "error" in py or "error" in js:
        assert py.get("error") == js.get("error")
        return
    assert py["fabric"] == js["fabric"]
    for name, cfg in py["configs"].items():
        assert cfg == js["configs"][name], f"{CASES[idx]['vendor']} {name} differs"
