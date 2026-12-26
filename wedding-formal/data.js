/* ============================================================================
   Shared data + storage for the formal wedding invitation and its RSVP hub.

   DEMO ONLY. Everything below is placeholder content, and every response is
   kept in this browser's localStorage, so the invitation and the hub share
   data when they are opened in the same browser. To track real guests across
   devices, point RSVPStore.submitResponse / getState at a real backend
   (Netlify Functions, Supabase, Google Sheets, etc.) and move the hub
   accounts to a real authentication service. A front-end login is a
   convenience for a demo, never security.
   ========================================================================== */
(function (global) {
  "use strict";

  const CONFIG = {
    partner1: "Name Here",
    partner2: "Name Here",
    monogram: "N & N",
    eventDateText: "Saturday, the Date Here",
    eventYear: "Year Here",
    venue: "Venue Name Here",
    city: "City Here, State Here",
    contactName: "Name Here",
    contactPhone: "Phone Here",
    storageKey: "formalWeddingRsvp.v1",
    sessionKey: "formalWeddingRsvp.session",

    /* Guest list. One entry per household: the phone number guests type at
       the RSVP step, and how many seats that household is allowed. */
    guests: [
      { id: "g01", name: "Guest Name Here 1", phone: "2025550101", seats: 2 },
      { id: "g02", name: "Guest Name Here 2", phone: "2025550102", seats: 4 },
      { id: "g03", name: "Guest Name Here 3", phone: "2025550103", seats: 1 },
      { id: "g04", name: "Guest Name Here 4", phone: "2025550104", seats: 3 },
      { id: "g05", name: "Guest Name Here 5", phone: "2025550105", seats: 2 },
      { id: "g06", name: "Guest Name Here 6", phone: "2025550106", seats: 5 },
      { id: "g07", name: "Guest Name Here 7", phone: "2025550107", seats: 2 },
      { id: "g08", name: "Guest Name Here 8", phone: "2025550108", seats: 2 },
    ],

    /* Hub log-ins (demo). role "admin" can edit the guest list and reset the
       demo data; role "viewer" can only look. */
    accounts: [
      { username: "host",    password: "demo1234", name: "Host Name Here",    role: "admin"  },
      { username: "planner", password: "demo1234", name: "Planner Name Here", role: "viewer" },
    ],

    /* Sample responses written the first time the site loads so the hub is
       not empty. "Reset demo data" in the hub restores exactly these. */
    sampleResponses: [
      { guestId: "g02", attending: true,  seats: 3, note: "Message here",  daysAgo: 6 },
      { guestId: "g03", attending: false, seats: 0, note: "",              daysAgo: 4 },
      { guestId: "g05", attending: true,  seats: 2, note: "",              daysAgo: 1 },
    ],
  };

  /* ------------------------------------------------------------------ utils */
  function normalizePhone(input) {
    let digits = String(input || "").replace(/\D/g, "");
    if (digits.length === 11 && digits[0] === "1") digits = digits.slice(1);
    return digits;
  }

  function formatPhone(digits) {
    const d = normalizePhone(digits);
    if (d.length === 10) return "(" + d.slice(0, 3) + ") " + d.slice(3, 6) + "-" + d.slice(6);
    if (d.length === 7) return d.slice(0, 3) + "-" + d.slice(3);
    return d || "";
  }

  function uid() {
    return "g" + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  }

  function daysAgoIso(days) {
    const t = new Date();
    t.setDate(t.getDate() - days);
    t.setHours(10 + days, 15, 0, 0);
    return t.toISOString();
  }

  /* ---------------------------------------------------------------- storage */
  function emptyState() {
    return { responses: {}, guestEdits: {}, addedGuests: [], activity: [], seeded: false };
  }

  function read() {
    try {
      const raw = global.localStorage.getItem(CONFIG.storageKey);
      if (!raw) return memState;
      const s = JSON.parse(raw);
      return Object.assign(emptyState(), s);
    } catch (e) {
      return memState;
    }
  }

  let memState = null;
  function write(state) {
    memState = state;
    try { global.localStorage.setItem(CONFIG.storageKey, JSON.stringify(state)); } catch (e) { /* storage may be unavailable */ }
    changeListeners.forEach(function (fn) { try { fn(); } catch (e) { /* ignore */ } });
  }

  function seed(state) {
    CONFIG.sampleResponses.forEach(function (s) {
      const at = daysAgoIso(s.daysAgo);
      state.responses[s.guestId] = { attending: s.attending, seats: s.seats, note: s.note, at: at, updatedAt: at };
      state.activity.unshift({ at: at, guestId: s.guestId, attending: s.attending, seats: s.seats });
    });
    state.seeded = true;
    return state;
  }

  function getState() {
    let s = read();
    if (!s) {
      s = seed(emptyState());
      write(s);
    }
    return s;
  }

  const changeListeners = [];

  /* ------------------------------------------------------------------ guests */
  function getGuests() {
    const s = getState();
    const base = CONFIG.guests.concat(s.addedGuests);
    return base
      .map(function (g) {
        const edit = s.guestEdits[g.id] || {};
        return Object.assign({}, g, edit);
      })
      .filter(function (g) { return !g.removed; });
  }

  function findGuestByPhone(input) {
    const d = normalizePhone(input);
    if (d.length < 7) return null;
    return getGuests().find(function (g) {
      const gp = normalizePhone(g.phone);
      return gp === d || (d.length === 7 && gp.slice(-7) === d);
    }) || null;
  }

  function getGuest(id) {
    return getGuests().find(function (g) { return g.id === id; }) || null;
  }

  function addGuest(data) {
    const s = getState();
    const phone = normalizePhone(data.phone);
    if (!data.name || phone.length < 7) throw new Error("A name and a phone number of at least 7 digits are required.");
    if (findGuestByPhone(phone)) throw new Error("That phone number is already on the guest list.");
    const g = { id: uid(), name: String(data.name).trim(), phone: phone, seats: Math.max(1, parseInt(data.seats, 10) || 1) };
    s.addedGuests.push(g);
    write(s);
    return g;
  }

  function updateGuest(id, patch) {
    const s = getState();
    const current = s.guestEdits[id] || {};
    const next = Object.assign({}, current);
    if (patch.name !== undefined) next.name = String(patch.name).trim();
    if (patch.seats !== undefined) next.seats = Math.max(1, parseInt(patch.seats, 10) || 1);
    if (patch.phone !== undefined) {
      const p = normalizePhone(patch.phone);
      const clash = findGuestByPhone(p);
      if (clash && clash.id !== id) throw new Error("That phone number belongs to another guest.");
      next.phone = p;
    }
    s.guestEdits[id] = next;
    /* If the seat allowance shrank below a confirmed count, cap the response. */
    const r = s.responses[id];
    if (r && r.attending && next.seats !== undefined && r.seats > next.seats) r.seats = next.seats;
    write(s);
  }

  function removeGuest(id) {
    const s = getState();
    s.guestEdits[id] = Object.assign({}, s.guestEdits[id] || {}, { removed: true });
    delete s.responses[id];
    write(s);
  }

  /* --------------------------------------------------------------- responses */
  function getResponse(guestId) {
    return getState().responses[guestId] || null;
  }

  function submitResponse(guestId, data) {
    const g = getGuest(guestId);
    if (!g) throw new Error("Guest not found.");
    const s = getState();
    const attending = !!data.attending;
    let seats = attending ? parseInt(data.seats, 10) || 0 : 0;
    if (attending) seats = Math.min(Math.max(seats, 1), g.seats);
    const now = new Date().toISOString();
    const existing = s.responses[guestId];
    s.responses[guestId] = {
      attending: attending,
      seats: seats,
      note: String(data.note || "").trim().slice(0, 300),
      at: existing ? existing.at : now,
      updatedAt: now,
    };
    s.activity.unshift({ at: now, guestId: guestId, attending: attending, seats: seats, update: !!existing });
    s.activity = s.activity.slice(0, 100);
    write(s);
    return s.responses[guestId];
  }

  function getActivity() {
    const s = getState();
    return s.activity.map(function (a) {
      const g = getGuest(a.guestId);
      return Object.assign({}, a, { guestName: g ? g.name : "Removed guest" });
    });
  }

  /* ----------------------------------------------------------------- summary */
  function rows() {
    const s = getState();
    return getGuests().map(function (g) {
      const r = s.responses[g.id] || null;
      let status = "pending";
      if (r) status = r.attending ? "confirmed" : "declined";
      return { guest: g, response: r, status: status };
    });
  }

  function summary() {
    const all = rows();
    const out = { households: all.length, seatsAllotted: 0, confirmedHouseholds: 0, declinedHouseholds: 0, pendingHouseholds: 0, seatsConfirmed: 0, seatsPending: 0 };
    all.forEach(function (row) {
      out.seatsAllotted += row.guest.seats;
      if (row.status === "confirmed") { out.confirmedHouseholds++; out.seatsConfirmed += row.response.seats; }
      else if (row.status === "declined") { out.declinedHouseholds++; }
      else { out.pendingHouseholds++; out.seatsPending += row.guest.seats; }
    });
    return out;
  }

  function toCSV() {
    const esc = function (v) { return '"' + String(v === undefined || v === null ? "" : v).replace(/"/g, '""') + '"'; };
    const lines = [["Guest", "Phone", "Seats allowed", "Status", "Seats confirmed", "Note", "First response", "Last update"].map(esc).join(",")];
    rows().forEach(function (row) {
      const r = row.response || {};
      lines.push([row.guest.name, formatPhone(row.guest.phone), row.guest.seats, row.status, r.attending ? r.seats : "", r.note || "", r.at || "", r.updatedAt || ""].map(esc).join(","));
    });
    return lines.join("\r\n");
  }

  function resetDemo() {
    write(seed(emptyState()));
  }

  function clearResponses() {
    const s = getState();
    s.responses = {};
    s.activity = [];
    write(s);
  }

  function onChange(fn) {
    changeListeners.push(fn);
    global.addEventListener("storage", function (e) {
      if (e.key === CONFIG.storageKey) fn();
    });
  }

  /* -------------------------------------------------------------------- auth */
  let memSession = null;
  const Auth = {
    login: function (username, password) {
      const u = String(username || "").trim().toLowerCase();
      const acct = CONFIG.accounts.find(function (a) { return a.username.toLowerCase() === u && a.password === password; });
      if (!acct) return null;
      const session = { username: acct.username, name: acct.name, role: acct.role, at: new Date().toISOString() };
      memSession = session;
      try { global.sessionStorage.setItem(CONFIG.sessionKey, JSON.stringify(session)); } catch (e) { /* storage may be unavailable */ }
      return session;
    },
    current: function () {
      try { return JSON.parse(global.sessionStorage.getItem(CONFIG.sessionKey) || "null") || memSession; } catch (e) { return memSession; }
    },
    logout: function () { memSession = null; try { global.sessionStorage.removeItem(CONFIG.sessionKey); } catch (e) { /* ignore */ } },
  };

  global.WEDDING_CONFIG = CONFIG;
  global.RSVPStore = {
    normalizePhone: normalizePhone,
    formatPhone: formatPhone,
    getState: getState,
    getGuests: getGuests,
    getGuest: getGuest,
    findGuestByPhone: findGuestByPhone,
    addGuest: addGuest,
    updateGuest: updateGuest,
    removeGuest: removeGuest,
    getResponse: getResponse,
    submitResponse: submitResponse,
    getActivity: getActivity,
    rows: rows,
    summary: summary,
    toCSV: toCSV,
    resetDemo: resetDemo,
    clearResponses: clearResponses,
    onChange: onChange,
  };
  global.HubAuth = Auth;
})(window);
