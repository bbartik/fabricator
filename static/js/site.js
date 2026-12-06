// Tabs + copy buttons. Tab groups: <div class="tabs" data-tabs="name" [data-hash]>
// with .tab[data-tab] buttons and .tab-panel[data-panel] panels (direct children only).
(function () {
  "use strict";

  function ownTabs(group) {
    const list = group.querySelector(":scope > .tab-list, :scope > .code-toolbar > .tab-list");
    return list ? Array.from(list.querySelectorAll(":scope > .tab")) : [];
  }
  function ownPanels(group) {
    return Array.from(group.querySelectorAll(":scope > .tab-panel"));
  }

  function select(group, key, fromUser) {
    ownTabs(group).forEach((t) => {
      const on = t.dataset.tab === key;
      t.classList.toggle("active", on);
      t.setAttribute("aria-selected", on ? "true" : "false");
    });
    ownPanels(group).forEach((p) => (p.hidden = p.dataset.panel !== key));
    if (fromUser && group.hasAttribute("data-hash")) history.replaceState(null, "", "#" + key);
    document.dispatchEvent(new CustomEvent("tabchange", { detail: { group: group.dataset.tabs, tab: key } }));
  }

  window.FabTabs = { select, init };

  function init(group) {
    const tabs = ownTabs(group);
    if (!tabs.length) return;
    tabs.forEach((t) => t.addEventListener("click", () => select(group, t.dataset.tab, true)));
    let start = tabs[0].dataset.tab;
    if (group.hasAttribute("data-hash")) {
      const h = location.hash.slice(1);
      if (tabs.some((t) => t.dataset.tab === h)) {
        start = h;
        requestAnimationFrame(() => group.scrollIntoView({ block: "start" }));
      }
    }
    select(group, start, false);
  }

  document.querySelectorAll(".tabs[data-tabs]").forEach(init);

  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-copy]");
    if (!btn) return;
    const pre = btn.closest(".tab-panel, .code-wrap").querySelector("pre");
    navigator.clipboard.writeText(pre.innerText).then(() => {
      const old = btn.textContent;
      btn.textContent = "Copied";
      setTimeout(() => (btn.textContent = old), 1200);
    });
  });
})();
