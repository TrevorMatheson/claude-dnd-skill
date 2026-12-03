// Filter pills: <div class="filters" data-filter-list="ID"> with buttons
// data-filter="tag" ("" = all). Items in #ID whose data-tags (space separated)
// lack the tag are hidden. No server round trip; without JS every item shows.
(function () {
  document.querySelectorAll(".filters[data-filter-list]").forEach(function (bar) {
    var list = document.getElementById(bar.getAttribute("data-filter-list"));
    if (!list) return;
    bar.addEventListener("click", function (ev) {
      var btn = ev.target.closest("button[data-filter]");
      if (!btn) return;
      var tag = btn.getAttribute("data-filter");
      bar.querySelectorAll("button[data-filter]").forEach(function (b) {
        b.setAttribute("aria-pressed", b === btn ? "true" : "false");
      });
      Array.prototype.forEach.call(list.children, function (item) {
        var tags = (item.getAttribute("data-tags") || "").split(/\s+/);
        item.hidden = !!tag && tags.indexOf(tag) < 0 && !item.hasAttribute("data-always");
      });
    });
  });
})();
