(function () {
  "use strict";

  // Without JavaScript the form submits normally; this only avoids full page reloads.
  const form = document.getElementById("discovery-form");
  const results = document.getElementById("discovery-results");
  if (!form || !results || !window.fetch) return;

  const root = form.closest(".discovery");
  const search = document.getElementById("q");
  let controller = null;
  let timer = null;

  function formQuery() {
    const params = new URLSearchParams();
    new FormData(form).forEach((value, key) => {
      if (String(value).trim() !== "") params.append(key, value);
    });
    return params;
  }

  function syncForm(params) {
    Array.from(form.elements).forEach((field) => {
      if (!field.name) return;
      const values = params.getAll(field.name).flatMap((v) => v.split(","));
      if (field.type === "checkbox") field.checked = values.includes(field.value);
      else if (field.tagName === "SELECT" || field.type !== "submit") field.value = values[0] || "";
    });
  }

  function updateFacets(facets) {
    document.querySelectorAll("[data-facet]").forEach((span) => {
      const counts = facets[span.dataset.facet] || {};
      span.textContent = `(${counts[span.dataset.value] || 0})`;
    });
  }

  async function load(params, push) {
    if (controller) controller.abort();
    controller = new AbortController();
    root.classList.add("loading");
    const query = params.toString();
    try {
      const response = await fetch(`${form.action}?${query}${query ? "&" : ""}partial=1`, {
        headers: { Accept: "application/json" },
        signal: controller.signal,
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      results.innerHTML = data.html; // rendered and escaped by Django
      updateFacets(data.facets);
      if (push) history.pushState(null, "", query ? `?${query}` : form.action);
    } catch (err) {
      if (err.name !== "AbortError") window.location.search = query;
    } finally {
      root.classList.remove("loading");
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    load(formQuery(), true);
  });

  form.addEventListener("change", (event) => {
    if (event.target === search) return;
    load(formQuery(), true);
  });

  search.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => load(formQuery(), true), 300);
  });

  // Chips and page links are plain links; follow them in place.
  results.addEventListener("click", (event) => {
    const link = event.target.closest("a[href^='?']");
    if (!link) return;
    event.preventDefault();
    const params = new URLSearchParams(link.getAttribute("href").slice(1));
    syncForm(params);
    load(params, true);
    if (params.has("page")) results.scrollIntoView({ behavior: "smooth", block: "start" });
  });

  window.addEventListener("popstate", () => {
    const params = new URLSearchParams(window.location.search);
    syncForm(params);
    load(params, false);
  });
})();
