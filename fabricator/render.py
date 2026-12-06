"""Render device configs from the fabric model with Jinja2.

Templates live in templates/configs/<vendor>/<role>.j2 and must stay
Nunjucks-compatible, because the browser generator renders the same files:
  * no Jinja-only filters/tests beyond the basics (loop.*, if/for/set, join)
  * no macros, includes, or `namespace()`
  * all logic belongs in fabricator/model.py, not in the template
"""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .model import build_fabric

ROOT = Path(__file__).resolve().parent.parent
CONFIG_TEMPLATES = ROOT / "templates" / "configs"

# Same options are passed to Nunjucks in static/js/generator.js.
ENV_OPTIONS = dict(trim_blocks=True, lstrip_blocks=True, keep_trailing_newline=True)

_env = Environment(
    loader=FileSystemLoader(str(CONFIG_TEMPLATES)),
    undefined=StrictUndefined,
    autoescape=False,
    **ENV_OPTIONS,
)


def template_sources() -> dict[str, str]:
    """{'arista/leaf': '<template text>', ...} for bundling into the site."""
    out = {}
    for path in sorted(CONFIG_TEMPLATES.glob("*/*.j2")):
        out[f"{path.parent.name}/{path.stem}"] = path.read_text()
    return out


def render_device(fabric: dict, device: dict) -> str:
    tmpl = _env.get_template(f"{fabric['vendor']}/{device['role']}.j2")
    return tmpl.render(fabric=fabric, dev=device)


def render_fabric(params: dict, vendor: str) -> tuple[dict, dict[str, str]]:
    fabric = build_fabric(params, vendor)
    return fabric, {d["name"]: render_device(fabric, d) for d in fabric["devices"]}
