# Fabricator — notes for Claude

- Static site on GitHub Pages; Python build (`python -m fabricator.build`) → `_site/`.
- `fabricator/model.py` and `static/js/model.js` are twins. Any change to one must be mirrored in the other; `tests/test_parity.py` enforces byte-identical output (run `npm install` first).
- Config templates in `templates/configs/` are rendered by Jinja2 *and* Nunjucks. Keep them logic-free: only `for`, `if`, `loop.*`, plain `{{ }}`. Precompute everything in the model. No macros, includes, `namespace`, or Jinja-only filters.
- Designs are data: `designs/<id>.yaml`, tags must exist in `designs/_taxonomy.yaml`.
- Owner is a CCIE/CCDE network architect: keep design prose technically precise, explain trade-offs, and flag vendor-specific gotchas in `vendor_notes`.
- Push straight to `main`; CI runs pytest then deploys Pages.
