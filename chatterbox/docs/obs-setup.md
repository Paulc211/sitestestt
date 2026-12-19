# OBS overlay setup and test checklist

The overlay is a web page the engine serves on loopback. OBS shows it with a Browser Source, which is
a built-in Chromium. Nothing is installed into OBS and nothing is sent to OBS: the page only listens.

## Add the Browser Source

1. Start CHATTERBOX (the engine must be running; the overlay reconnects by itself if it is not).
2. In OBS: Sources, +, **Browser**. Name it "CHATTERBOX chat".
3. URL: `http://127.0.0.1:8711/overlay` (shown with a copy button in the app's OBS · OVERLAY card).
4. Width 1920, height 1080 (or your canvas size). Leave *Custom CSS* empty. Leave the background
   transparent; the page paints nothing outside the message cards.
5. Recommended: tick *Shutdown source when not visible* and *Refresh browser when scene becomes
   active*. Do not tick *Control audio via OBS* (there is no audio).
6. Position and resize the source like any other. The page lays out from the corner you choose.

## Options

Set defaults in `config.yaml` under `overlay:`; override per source with query parameters:

| Parameter | Meaning | Example |
|---|---|---|
| `position` | `bottom-left` (default), `bottom-right`, `top-left`, `top-right` | `?position=bottom-right` |
| `scale` | Font and spacing multiplier, 0.5 to 3 | `?scale=1.3` |
| `max` | Messages kept on screen, 1 to 30 | `?max=6` |
| `ttl` | Seconds before a message fades out | `?ttl=20` |
| `style` | `cards` (default) or `compact` single-line | `?style=compact` |
| `label` | `0` hides the "simulated audience" label | `?label=0` |

Example: `http://127.0.0.1:8711/overlay?position=bottom-right&scale=1.3&max=6&ttl=20`

## What the overlay shows

Audience messages for the **current session** only, with persona colours, `↳ @handle` when one
persona answers another, and a highlighted card for a key moment. Starting or ending a session
clears it. While the session is paused nothing new appears.

## What is mocked in Phase 1

- **Replay buffer saves.** "Mark clip" and strong key moments write a `moments` row and ask the OBS
  client to save the replay buffer. The Phase 1 client is a mock: it logs the request and returns
  `saved: false`. The UI says "logged only, nothing saved". The real OBS WebSocket client is Phase 2
  and will use the same interface (`engine/integrations/obs.py`).
- **OBS connection status** shows "mock · not connected" because there is no connection.

## Test checklist for the Windows PC (not yet done; this milestone was tested on Linux)

- [ ] Browser Source renders transparent over the game capture (no black box).
- [ ] Messages appear within a second of the app showing them; fade after `ttl`.
- [ ] Restarting the engine while OBS is open: the source reconnects without a refresh.
- [ ] *Shutdown source when not visible* on: switching scenes away and back shows recent messages again.
- [ ] CPU of the OBS browser process stays negligible while idle (the page does nothing between messages).
- [ ] The page refuses writes: opening DevTools in the source and sending `{"type":"say"}` on its socket gets a 401 error, not a reply.
