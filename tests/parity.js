// Reads {"cases":[{"params":{...},"vendor":"arista"}], "templates":{...}} on stdin,
// writes [{"fabric":...,"configs":{...}} | {"error": "..."}] on stdout.
const nunjucks = require("nunjucks");
const { buildFabric } = require("../static/js/model.js");
const { makeRenderer } = require("../static/js/render.js");

let input = "";
process.stdin.on("data", (c) => (input += c));
process.stdin.on("end", () => {
  const { cases, templates } = JSON.parse(input);
  const r = makeRenderer(nunjucks, templates);
  const out = cases.map(({ params, vendor }) => {
    try {
      const fabric = buildFabric(params, vendor);
      return { fabric, configs: r.renderFabric(fabric) };
    } catch (e) {
      return { error: e.message };
    }
  });
  process.stdout.write(JSON.stringify(out));
});
