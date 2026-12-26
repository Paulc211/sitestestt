# Formal wedding invitation + RSVP hub (demo)

Deploy this folder as its own site (Netlify publish directory: `wedding-formal`).

- `index.html` — the invitation. Guests enter their phone number in the RSVP section, see how many seats are reserved for them, choose how many will attend (or decline), confirm, and get a "Confirmation sent" message.
- `hub/index.html` — the host and planner hub. Sign in to see households, seat counts, confirmed / declined / pending, recent activity, CSV export. Admins can add or edit guests and reset the demo data.
- `data.js` — the one file to edit: couple details, the guest list (name, phone, seats allowed), hub log-ins, and the sample responses.

## Replacing the placeholders

- Names, dates, addresses and messages: search the two HTML files for `Here` (Name Here, Address Here, Message Here, Time Here, ...).
- Photos: every `<div class="ph"><span>picture here</span></div>` is a photo slot. Swap it for an `<img>` as the comment above it shows.
- Guest list and log-ins: edit `guests` and `accounts` in `data.js`. Remove the "Demo guest list" hint in the RSVP card and the "Demo log-ins" hint on the hub before sharing.

## Demo limits

- Responses are stored in the browser's localStorage, so the invitation and the hub only share data when opened in the same browser. A real deployment needs a small backend (Netlify Functions, Supabase, a Google Sheet, ...) behind `RSVPStore.submitResponse` and `getState`.
- The hub login is a front-end check against `data.js`. It keeps casual visitors out of a demo but is not security; use a real auth service before tracking real guests.
- "Confirmation sent" is a message only; no SMS or email is sent.
