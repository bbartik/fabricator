// Browser/Node counterpart of fabricator/render.py: Nunjucks with the same
// whitespace options as the Jinja2 environment.
(function (root) {
  "use strict";

  function makeRenderer(nunjucks, templates) {
    const env = new nunjucks.Environment(null, {
      autoescape: false,
      trimBlocks: true,
      lstripBlocks: true,
      throwOnUndefined: true,
    });
    const compiled = {};
    function get(key) {
      if (!(key in templates)) throw new Error(`No template for ${key}`);
      if (!compiled[key]) compiled[key] = nunjucks.compile(templates[key], env, key);
      return compiled[key];
    }
    function renderDevice(fabric, dev) {
      return get(`${fabric.vendor}/${dev.role}`).render({ fabric, dev });
    }
    function renderFabric(fabric) {
      const out = {};
      for (const d of fabric.devices) out[d.name] = renderDevice(fabric, d);
      return out;
    }
    return { renderDevice, renderFabric };
  }

  const api = { makeRenderer };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.FabricRender = api;
})(typeof window !== "undefined" ? window : globalThis);
