(function () {
  "use strict";

  const root = document.getElementById("dashboard");
  if (!root || !root.dataset.query) return;

  const query = root.dataset.query;
  const styles = getComputedStyle(root);
  const color = (name) => styles.getPropertyValue(name).trim();
  const SERIES = [color("--series-1"), color("--series-2"), color("--series-3")];
  const GRID = color("--grid");
  const inr = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR", maximumFractionDigits: 0 });
  const num = new Intl.NumberFormat("en-IN");
  const charts = {};

  // Build DOM nodes with textContent only, so data never becomes HTML.
  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([key, value]) => {
      if (key === "text") node.textContent = value;
      else if (key === "class") node.className = value;
      else node.setAttribute(key, value);
    });
    (children || []).forEach((child) => child && node.appendChild(child));
    return node;
  }

  function delta(value) {
    if (value === null || value === undefined) return el("span", { class: "kpi-sub", text: "no earlier data" });
    const up = value >= 0;
    return el("span", {
      class: up ? "delta-up" : "delta-down",
      text: `${up ? "▲" : "▼"} ${Math.abs(value)}% vs previous period`,
    });
  }

  function kpi(label, value, sub) {
    return el("div", { class: "col-6 col-lg-3 mb-3" }, [
      el("div", { class: "card kpi" }, [
        el("div", { class: "kpi-label", text: label }),
        el("div", { class: "kpi-value", text: value }),
        sub,
      ]),
    ]);
  }

  function table(headers, rows, numericFrom) {
    const head = el("thead", {}, [
      el("tr", {}, headers.map((h, i) => el("th", { class: i >= numericFrom ? "text-right" : "", text: h }))),
    ]);
    const body = el("tbody", {}, rows.map((cells) =>
      el("tr", {}, cells.map((c, i) => c instanceof Node
        ? el("td", {}, [c])
        : el("td", { class: i >= numericFrom ? "text-right" : "", text: c })))
    ));
    return el("div", { class: "table-responsive" }, [
      el("table", { class: "table table-sm mb-0" }, [head, body]),
    ]);
  }

  function meter(pct) {
    const bar = el("span");
    bar.style.width = `${Math.min(pct, 100)}%`;
    return el("div", { class: "d-flex align-items-center" }, [
      el("div", { class: "meter flex-grow-1 mr-2" }, [bar]),
      el("span", { text: `${pct}%` }),
    ]);
  }

  function periodLabel(iso, granularity) {
    const d = new Date(`${iso}T00:00:00`);
    if (granularity === "year") return String(d.getFullYear());
    if (granularity === "month") return d.toLocaleDateString("en-IN", { month: "short", year: "numeric" });
    return d.toLocaleDateString("en-IN", { day: "numeric", month: "short" });
  }

  function drawChart(key, canvas, type, labels, datasets, money) {
    if (charts[key]) charts[key].destroy();
    charts[key] = new Chart(canvas, {
      type,
      data: { labels, datasets },
      options: {
        maintainAspectRatio: false,
        animation: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: { display: datasets.length > 1, position: "top", align: "start" },
          tooltip: {
            callbacks: { label: (ctx) => `${ctx.dataset.label}: ${money ? inr.format(ctx.parsed.y) : num.format(ctx.parsed.y)}` },
          },
        },
        scales: {
          x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkipPadding: 12 } },
          y: {
            beginAtZero: true,
            grid: { color: GRID },
            border: { display: false },
            ticks: { callback: (v) => (money ? inr.format(v) : num.format(v)) },
          },
        },
      },
    });
  }

  function line(label, data, colorValue) {
    return { label, data, borderColor: colorValue, backgroundColor: colorValue, borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: 0 };
  }

  function bars(label, data, colorValue) {
    return { label, data, backgroundColor: colorValue, borderRadius: 4, borderSkipped: "bottom", maxBarThickness: 28 };
  }

  const render = {
    summary(section, data) {
      const cards = section.querySelector("#period-cards");
      cards.replaceChildren(...data.periods.map((p) =>
        kpi(`Net revenue, ${p.label.toLowerCase()}`, inr.format(p.net),
          el("div", { class: "kpi-sub", text: `${inr.format(p.gross)} gross, ${inr.format(p.refunds)} refunded, ${num.format(p.bookings)} bookings` }))
      ));
      const r = data.range;
      section.querySelector("#range-cards").replaceChildren(
        kpi("Net revenue in range", inr.format(r.net), delta(data.growth.net)),
        kpi("Gross and refunds", inr.format(r.gross), el("div", { class: "kpi-sub", text: `${inr.format(r.refunds)} refunded` })),
        kpi("Bookings in range", num.format(r.bookings), delta(data.growth.bookings)),
        kpi("Tickets sold", num.format(r.tickets), el("div", { class: "kpi-sub", text: `average ${inr.format(r.avg_ticket_price)} per ticket` })),
      );
    },

    revenue(section, data) {
      const labels = data.series.map((p) => periodLabel(p.period, data.granularity));
      drawChart("revenue", section.querySelector("canvas"), "line", labels, [
        line("Gross", data.series.map((p) => p.gross), SERIES[0]),
        line("Net", data.series.map((p) => p.net), SERIES[2]),
        line("Refunds", data.series.map((p) => p.refunds), SERIES[1]),
      ], true);
    },

    bookings(section, data) {
      const labels = data.series.map((p) => periodLabel(p.period, data.granularity));
      section.querySelector("[data-role=note]").replaceChildren(
        el("span", { text: `${num.format(data.total)} bookings in this range against ${num.format(data.previous_total)} in the period before. ` }),
        delta(data.growth),
      );
      drawChart("bookings", section.querySelector("canvas"), "bar", labels, [
        bars("Bookings", data.series.map((p) => p.bookings), SERIES[0]),
      ], false);
      charts.bookings.options.plugins.tooltip.callbacks.afterLabel = (ctx) => {
        const point = data.series[ctx.dataIndex];
        const g = point.growth === null ? "no earlier period" : `${point.growth}% vs previous`;
        return `${num.format(point.tickets)} tickets, ${g}`;
      };
    },

    occupancy(section, data) {
      const body = section.querySelector(".widget-body");
      if (!data.theaters.length) {
        body.replaceChildren(el("p", { class: "text-muted mb-0", text: "No shows in this range." }));
        return;
      }
      const tbody = el("tbody");
      data.theaters.forEach((t) => {
        const toggle = el("tr", { class: "theater-toggle", tabindex: "0", "aria-expanded": "false" }, [
          el("td", { text: `▸ ${t.name}` }),
          el("td", { class: "text-right", text: num.format(t.shows) }),
          el("td", { class: "text-right", text: `${num.format(t.booked)} / ${num.format(t.seats)}` }),
          el("td", {}, [meter(t.occupancy)]),
        ]);
        const screens = t.screens.map((s) =>
          el("tr", { class: "screen-row d-none" }, [
            el("td", { class: "pl-4", text: s.name }),
            el("td", { class: "text-right", text: num.format(s.shows) }),
            el("td", { class: "text-right", text: `${num.format(s.booked)} / ${num.format(s.seats)}` }),
            el("td", {}, [meter(s.occupancy)]),
          ])
        );
        const flip = () => {
          const open = toggle.getAttribute("aria-expanded") !== "true";
          toggle.setAttribute("aria-expanded", String(open));
          toggle.firstChild.textContent = `${open ? "▾" : "▸"} ${t.name}`;
          screens.forEach((r) => r.classList.toggle("d-none", !open));
        };
        toggle.addEventListener("click", flip);
        toggle.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); flip(); } });
        tbody.appendChild(toggle);
        screens.forEach((r) => tbody.appendChild(r));
      });
      const head = el("thead", {}, [el("tr", {}, [
        el("th", { text: "Theater" }), el("th", { class: "text-right", text: "Shows" }),
        el("th", { class: "text-right", text: "Booked / seats" }), el("th", { text: "Occupancy" }),
      ])]);
      body.replaceChildren(
        el("p", { class: "mb-2", text: `Overall occupancy: ${data.overall}%` }),
        el("div", { class: "table-responsive" }, [el("table", { class: "table table-sm mb-0" }, [head, tbody])]),
      );
    },

    movies(section, data) {
      const body = section.querySelector(".widget-body");
      if (!data.by_tickets.length) {
        body.replaceChildren(el("p", { class: "text-muted mb-0", text: "No confirmed bookings in this range." }));
        return;
      }
      body.replaceChildren(
        el("h6", { class: "mt-2", text: "By tickets sold" }),
        table(["#", "Movie", "Tickets", "Revenue"],
          data.by_tickets.map((m, i) => [i + 1, m.title, num.format(m.tickets), inr.format(m.revenue)]), 2),
        el("h6", { class: "mt-3", text: "By revenue" }),
        table(["#", "Movie", "Revenue", "Tickets"],
          data.by_revenue.map((m, i) => [i + 1, m.title, inr.format(m.revenue), num.format(m.tickets)]), 2),
      );
    },

    theaters(section, data) {
      const body = section.querySelector(".widget-body");
      if (!data.by_revenue.length && !data.by_occupancy.length) {
        body.replaceChildren(el("p", { class: "text-muted mb-0", text: "No data in this range." }));
        return;
      }
      body.replaceChildren(
        el("h6", { class: "mt-2", text: "By revenue" }),
        table(["#", "Theater", "Revenue", "Tickets"],
          data.by_revenue.map((t, i) => [i + 1, t.name, inr.format(t.revenue), num.format(t.tickets)]), 2),
        el("h6", { class: "mt-3", text: "By occupancy" }),
        table(["#", "Theater", "Occupancy"],
          data.by_occupancy.map((t, i) => [i + 1, t.name, meter(t.occupancy)]), 2),
      );
    },

    peak(section, data) {
      const note = section.querySelector("[data-role=note]");
      note.textContent = data.peak_hour === null
        ? "No bookings in this range."
        : `Busiest hour: ${String(data.peak_hour).padStart(2, "0")}:00 to ${String(data.peak_hour + 1).padStart(2, "0")}:00. Busiest day: ${data.peak_weekday}. Times are IST.`;
      const max = Math.max(1, ...data.grid.flat());
      const header = el("tr", {}, [el("th"), ...Array.from({ length: 24 }, (_, h) => el("th", { text: h % 3 === 0 ? String(h) : "" }))]);
      const rows = data.grid.map((hours, d) => el("tr", {}, [
        el("th", { class: "text-left", text: data.weekdays[d] }),
        ...hours.map((count, h) => {
          const cell = el("td", { title: `${data.weekdays[d]} ${h}:00 - ${num.format(count)} bookings` });
          // One hue, light to dark: opacity grows with the count.
          cell.style.background = count ? `rgba(37, 125, 224, ${0.12 + 0.88 * (count / max)})` : "#f3f3f3";
          return cell;
        }),
      ]));
      const wrap = section.querySelector("[data-role=heatmap]");
      wrap.replaceChildren(
        el("table", { class: "heatmap", "aria-label": "Bookings by weekday and hour" }, [el("thead", {}, [header]), el("tbody", {}, rows)]),
        el("div", { class: "small text-muted mt-1", text: `Darker means more bookings (darkest = ${num.format(max)}). Hover a cell for its count.` }),
      );
      wrap.classList.remove("skeleton");
      drawChart("peak", section.querySelector("canvas"), "bar",
        data.by_hour.map((_, h) => `${h}:00`), [bars("Bookings", data.by_hour, SERIES[0])], false);
    },

    cancellations(section, data) {
      const body = section.querySelector(".widget-body");
      const hours = data.avg_hours_to_cancel === null ? "-" : `${data.avg_hours_to_cancel} h`;
      body.replaceChildren(
        table(["", ""], [
          ["Bookings sold", num.format(data.sold)],
          ["Cancelled", `${num.format(data.cancelled)} (${data.rate}%)`],
          ["Value of cancelled bookings", inr.format(data.cancelled_amount)],
          ["Average time from booking to cancellation", hours],
          ["Refunds raised", `${num.format(data.refund_count)} for ${inr.format(data.refund_amount)}`],
        ], 1),
        el("h6", { class: "mt-3", text: "Refunds by status" }),
        table(["Status", "Count", "Amount"],
          data.refunds_by_status.map((s) => [s.status, num.format(s.count), inr.format(s.amount)]), 1),
      );
    },

    users(section, data) {
      section.querySelector(".widget-body").replaceChildren(
        table(["", ""], [
          ["New users in range", num.format(data.new_users)],
          ["Total users at end of range", num.format(data.total_users)],
          ["Users who booked in range", num.format(data.active_bookers)],
        ], 1),
      );
      const labels = data.series.map((p) => periodLabel(p.period, data.granularity));
      const canvases = section.querySelectorAll("canvas");
      drawChart("newUsers", canvases[0], "bar", labels, [bars("New users", data.series.map((p) => p.new_users), SERIES[0])], false);
      drawChart("totalUsers", canvases[1], "line", labels, [line("Total users", data.series.map((p) => p.total_users), SERIES[0])], false);
    },
  };

  async function load(section) {
    const name = section.dataset.widget;
    try {
      const response = await fetch(`${root.dataset.api.replace("NAME", name)}?${query}`, {
        headers: { Accept: "application/json" },
        credentials: "same-origin",
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      render[name](section, await response.json());
    } catch (err) {
      const target = section.querySelector(".widget-body") || section.querySelector(".card");
      target.appendChild(el("div", { class: "alert alert-warning mt-2 mb-0", text: `Could not load this widget (${err.message}). Try Refresh.` }));
    } finally {
      section.querySelectorAll(".skeleton").forEach((node) => node.classList.remove("skeleton"));
    }
  }

  function loadAll() {
    return Promise.all(Array.from(root.querySelectorAll("[data-widget]")).map(load)).then(() => {
      document.getElementById("updated").textContent = `Updated ${new Date().toLocaleTimeString("en-IN")}`;
    });
  }

  document.getElementById("refresh").addEventListener("click", loadAll);
  let timer = null;
  document.getElementById("auto-refresh").addEventListener("change", (event) => {
    clearInterval(timer);
    if (event.target.checked) timer = setInterval(loadAll, Number(root.dataset.refresh) * 1000);
  });
  document.querySelectorAll("#exports [data-report]").forEach((link) => {
    link.href = `${root.dataset.export.replace("NAME", link.dataset.report)}?${query}`;
  });

  loadAll();
})();
