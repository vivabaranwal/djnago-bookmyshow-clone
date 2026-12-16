(function () {
  "use strict";

  const config = JSON.parse(document.getElementById("seat-config").textContent);
  const grid = document.getElementById("seat-grid");
  const message = document.getElementById("seat-message");
  const summary = document.getElementById("selection-summary");
  const proceedBtn = document.getElementById("proceed-btn");
  const selectStep = document.getElementById("select-step");
  const checkoutStep = document.getElementById("checkout-step");
  const countdown = document.getElementById("countdown");
  const payBtn = document.getElementById("pay-btn");
  const paymentMessage = document.getElementById("payment-message");
  const POLL_MS = 3000;
  const MAX_POLL_MS = 30000;

  let seats = [];
  let selected = new Set();
  let hold = null;
  let editing = false;
  let bookingRef = null;
  let paying = false;
  let etag = null;
  let clockOffset = 0;
  let pollTimer = null;
  let pollDelay = POLL_MS;
  let tickTimer = null;

  function csrfToken() {
    const match = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  function showMessage(text, kind) {
    message.textContent = text;
    message.className = "alert alert-" + (kind || "warning");
  }

  function clearMessage() {
    message.className = "alert d-none";
    message.textContent = "";
  }

  async function api(url, method, body) {
    const response = await fetch(url, {
      method: method,
      credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = response.status === 204 ? null : await response.json().catch(() => null);
    return { ok: response.ok, status: response.status, data: data };
  }

  function holdUrl(id) {
    return config.holdDetailUrl.replace("00000000-0000-0000-0000-000000000000", id);
  }

  function formatPrice(value) {
    return "Rs " + Number(value).toFixed(2);
  }

  function seatButton(seat) {
    const button = document.createElement("button");
    button.type = "button";
    button.dataset.id = seat.id;
    button.textContent = seat.number;
    let state = seat.status;
    if (selected.has(seat.id) && state === "available") state = "mine";
    if (state === "selected_by_me") state = "mine";
    button.className = "seat " + state;

    const labels = {
      available: "available",
      mine: "selected by you",
      reserved: "reserved by someone else",
      booked: "booked",
    };
    button.setAttribute(
      "aria-label",
      `Seat ${seat.label}, ${seat.category}, ${formatPrice(seat.price)}, ${labels[state]}`
    );
    button.setAttribute("aria-pressed", state === "mine" ? "true" : "false");
    button.title = `${seat.label} - ${seat.category} - ${formatPrice(seat.price)}`;
    if (state === "reserved" || state === "booked") {
      button.disabled = true;
    }
    return button;
  }

  function render() {
    const focusedId = document.activeElement && document.activeElement.dataset
      ? document.activeElement.dataset.id
      : null;
    const fragment = document.createDocumentFragment();
    let lastRow = null;
    let lastCategory = null;
    let rowEl = null;

    seats.forEach(function (seat) {
      if (seat.category !== lastCategory) {
        const heading = document.createElement("div");
        heading.className = "seat-category";
        heading.textContent = `${seat.category} - ${formatPrice(seat.price)}`;
        fragment.appendChild(heading);
        lastCategory = seat.category;
      }
      if (seat.row !== lastRow) {
        rowEl = document.createElement("div");
        rowEl.className = "seat-row";
        const label = document.createElement("span");
        label.className = "seat-row-label";
        label.textContent = seat.row;
        rowEl.appendChild(label);
        fragment.appendChild(rowEl);
        lastRow = seat.row;
      }
      rowEl.appendChild(seatButton(seat));
    });

    grid.replaceChildren(fragment);
    if (focusedId) {
      const again = grid.querySelector(`[data-id="${focusedId}"]`);
      if (again) again.focus();
    }
    renderSummary();
  }

  function renderSummary() {
    const chosen = seats.filter((s) => selected.has(s.id));
    if (!chosen.length) {
      summary.textContent = "No seats selected.";
      proceedBtn.disabled = true;
      return;
    }
    const total = chosen.reduce((sum, s) => sum + Number(s.price), 0);
    summary.textContent = `${chosen.map((s) => s.label).join(", ")} - about ${formatPrice(total)}`;
    proceedBtn.disabled = false;
  }

  async function loadSeats() {
    const headers = etag ? { "If-None-Match": etag } : {};
    let response;
    try {
      response = await fetch(config.seatsUrl, { credentials: "same-origin", headers: headers });
    } catch (err) {
      response = null;
    }
    if (!response || (!response.ok && response.status !== 304)) {
      pollDelay = Math.min(pollDelay * 2, MAX_POLL_MS);
      return;
    }
    pollDelay = POLL_MS;
    if (response.status === 304) return;
    etag = response.headers.get("ETag");
    const data = await response.json();
    clockOffset = new Date(data.server_time).getTime() - Date.now();
    seats = data.seats;

    const taken = [];
    selected.forEach(function (id) {
      const seat = seats.find((s) => s.id === id);
      if (!seat || (seat.status !== "available" && seat.status !== "selected_by_me")) {
        selected.delete(id);
        if (seat) taken.push(seat.label);
      }
    });
    if (taken.length && !hold) {
      showMessage(`Sorry, these seats were just taken: ${taken.join(", ")}`);
    }

    if (data.my_hold && editing) {
      hold = data.my_hold;
    } else if (data.my_hold) {
      showHold(data.my_hold);
    } else if (hold && !paying) {
      expireHold();
    }
    render();
  }

  function toggleSeat(id) {
    const seat = seats.find((s) => s.id === id);
    if (!seat || seat.status === "reserved" || seat.status === "booked") return;
    if (selected.has(id)) {
      selected.delete(id);
    } else {
      if (selected.size >= config.maxSeats) {
        showMessage(`You can select at most ${config.maxSeats} seats.`);
        return;
      }
      selected.add(id);
    }
    clearMessage();
    render();
  }

  grid.addEventListener("click", function (event) {
    const button = event.target.closest("button.seat");
    if (button) toggleSeat(Number(button.dataset.id));
  });

  grid.addEventListener("keydown", function (event) {
    const button = event.target.closest("button.seat");
    if (!button) return;
    const moves = { ArrowLeft: [0, -1], ArrowRight: [0, 1], ArrowUp: [-1, 0], ArrowDown: [1, 0] };
    const move = moves[event.key];
    if (!move) return;
    event.preventDefault();
    const rows = Array.from(grid.querySelectorAll(".seat-row"));
    const rowIndex = rows.indexOf(button.closest(".seat-row"));
    const rowSeats = Array.from(rows[rowIndex].querySelectorAll("button.seat"));
    const colIndex = rowSeats.indexOf(button);
    const targetRow = rows[rowIndex + move[0]];
    if (!targetRow) return;
    const targetSeats = Array.from(targetRow.querySelectorAll("button.seat"));
    const target = targetSeats[Math.min(Math.max(colIndex + move[1], 0), targetSeats.length - 1)];
    if (target) target.focus();
  });

  function showHold(data) {
    hold = data;
    selected = new Set(data.seat_ids);
    document.getElementById("held-seats").textContent = data.seats.join(", ");
    const rows = document.getElementById("price-rows");
    rows.replaceChildren();
    data.categories.forEach(function (c) {
      const tr = document.createElement("tr");
      [c.category, c.count, formatPrice(c.unit_price), formatPrice(c.subtotal)].forEach(
        function (value, index) {
          const td = document.createElement("td");
          td.textContent = value;
          if (index === 3) td.className = "text-right";
          tr.appendChild(td);
        }
      );
      rows.appendChild(tr);
    });
    document.getElementById("price-total").textContent = formatPrice(data.total);
    if (!bookingRef) payBtn.textContent = `Pay ${formatPrice(data.total)}`;
    selectStep.classList.add("d-none");
    checkoutStep.classList.remove("d-none");
    startTimer();
  }

  function resetPayment() {
    bookingRef = null;
    paying = false;
    payBtn.disabled = false;
    payBtn.classList.remove("d-none");
    paymentMessage.className = "alert d-none";
  }

  function expireHold() {
    resetPayment();
    hold = null;
    editing = false;
    proceedBtn.textContent = "Proceed";
    selected.clear();
    stopTimer();
    checkoutStep.classList.add("d-none");
    selectStep.classList.remove("d-none");
    showMessage("Your seats were released because the 2 minute hold expired.");
  }

  function startTimer() {
    stopTimer();
    tick();
    tickTimer = setInterval(tick, 1000);
  }

  function stopTimer() {
    if (tickTimer) clearInterval(tickTimer);
    tickTimer = null;
  }

  function tick() {
    if (!hold) return;
    const left = Math.max(0, new Date(hold.expires_at).getTime() - (Date.now() + clockOffset));
    const seconds = Math.ceil(left / 1000);
    countdown.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
    countdown.parentElement.classList.toggle("urgent", seconds <= 30);
    if (left <= 0) {
      expireHold();
      etag = null;
      loadSeats();
    }
  }

  function handleError(result) {
    const data = result.data || {};
    if (result.status === 403 || result.status === 401) {
      window.location.href = config.loginUrl;
      return;
    }
    if (result.status === 410) {
      expireHold();
    } else {
      showMessage(data.error || data.detail || "Something went wrong. Please try again.");
    }
    if (data.unavailable) {
      seats.forEach(function (s) {
        if (data.unavailable.includes(s.label)) selected.delete(s.id);
      });
    }
    etag = null;
    loadSeats();
  }

  proceedBtn.addEventListener("click", async function () {
    if (!config.loggedIn) {
      window.location.href = config.loginUrl;
      return;
    }
    proceedBtn.disabled = true;
    const ids = Array.from(selected);
    const result = await api(config.holdUrl, "POST", { seat_ids: ids });
    if (result.ok) {
      editing = false;
      proceedBtn.textContent = "Proceed";
      clearMessage();
      showHold(result.data);
      etag = null;
      loadSeats();
    } else {
      handleError(result);
    }
    renderSummary();
  });

  document.getElementById("change-btn").addEventListener("click", function () {
    editing = true;
    checkoutStep.classList.add("d-none");
    selectStep.classList.remove("d-none");
    proceedBtn.textContent = "Update seats";
    render();
  });

  document.getElementById("release-btn").addEventListener("click", async function () {
    if (!hold) return;
    if (bookingRef) {
      await api(config.releaseBookingUrl.replace("BOOKING_REF", bookingRef), "POST");
    } else {
      await api(holdUrl(hold.id), "DELETE");
    }
    resetPayment();
    hold = null;
    editing = false;
    selected.clear();
    stopTimer();
    checkoutStep.classList.add("d-none");
    selectStep.classList.remove("d-none");
    proceedBtn.textContent = "Proceed";
    showMessage("Your seats were released.", "info");
    etag = null;
    loadSeats();
  });

  function showPaymentMessage(text, kind) {
    paymentMessage.textContent = text;
    paymentMessage.className = "alert alert-" + kind;
  }

  function afterAttempt(result, text) {
    const state = result.data || {};
    if (state.can_retry) {
      const left = state.attempts_left;
      showPaymentMessage(`${text} You can retry (${left} attempt${left === 1 ? "" : "s"} left) or release the seats.`, "warning");
      payBtn.textContent = "Retry payment";
      payBtn.disabled = false;
    } else {
      showPaymentMessage(`${text} No more attempts are possible, so your seats were released.`, "danger");
      payBtn.classList.add("d-none");
      etag = null;
      loadSeats();
    }
  }

  function openCheckout(order) {
    let finished = false;
    const checkout = new window.Razorpay({
      key: order.key_id,
      amount: order.amount,
      currency: order.currency,
      name: order.name,
      description: order.description,
      order_id: order.order_id,
      prefill: order.prefill,
      handler: async function (response) {
        finished = true;
        paying = true;
        showPaymentMessage("Payment received. Verifying with the server...", "info");
        const result = await api(config.paymentVerifyUrl, "POST", response);
        if (result.ok) {
          window.location.href = result.data.redirect;
        } else {
          paying = false;
          showPaymentMessage((result.data && result.data.error) || "Payment verification failed.", "danger");
        }
      },
      modal: {
        ondismiss: async function () {
          if (finished) return;
          const result = await api(config.paymentCancelUrl, "POST", { razorpay_order_id: order.order_id });
          afterAttempt(result, "Payment cancelled.");
        },
      },
    });
    checkout.on("payment.failed", async function (response) {
      const reason = (response.error && response.error.description) || "Payment failed";
      const result = await api(config.paymentFailedUrl, "POST", {
        razorpay_order_id: order.order_id,
        reason: reason,
      });
      afterAttempt(result, `Payment failed: ${reason}.`);
    });
    checkout.open();
  }

  payBtn.addEventListener("click", async function () {
    if (!hold) return;
    if (typeof window.Razorpay === "undefined") {
      showPaymentMessage("The payment window could not be loaded. Check your connection and try again.", "danger");
      return;
    }
    payBtn.disabled = true;
    const result = await api(config.paymentStartUrl, "POST", { hold_id: hold.id });
    if (!result.ok) {
      payBtn.disabled = false;
      showPaymentMessage((result.data && result.data.error) || "Could not start the payment.", "danger");
      etag = null;
      loadSeats();
      return;
    }
    bookingRef = result.data.booking_ref;
    paymentMessage.className = "alert d-none";
    openCheckout(result.data);
  });

  async function poll() {
    await loadSeats();
    pollTimer = setTimeout(poll, pollDelay);
  }

  document.addEventListener("visibilitychange", function () {
    clearTimeout(pollTimer);
    if (!document.hidden) poll();
  });

  poll();
})();
