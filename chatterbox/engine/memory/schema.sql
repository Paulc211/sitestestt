-- CHATTERBOX persistent store. One SQLite file per user. Created idempotently.
PRAGMA journal_mode = WAL;

CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  started_at REAL NOT NULL,
  ended_at REAL,
  game TEXT,
  scene TEXT,
  notes TEXT,
  config_snapshot TEXT,           -- JSON of the config at session start
  state TEXT,                     -- live | paused | ended
  title TEXT,
  paused_at REAL,                 -- set while paused
  paused_s REAL DEFAULT 0,        -- total paused time, excluded from the session's duration
  ended_reason TEXT,              -- user | replaced | engine stopped | ...
  summary TEXT                    -- JSON written at end: messages, moments, spend, duration
);

CREATE TABLE IF NOT EXISTS transcript_segments (
  id INTEGER PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  ts REAL NOT NULL,
  end_ts REAL,
  text TEXT NOT NULL,
  language TEXT,                  -- en | es | mixed
  source TEXT NOT NULL            -- mock | whisper | deepgram | typed
);

CREATE TABLE IF NOT EXISTS chat_messages (
  id INTEGER PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  ts REAL NOT NULL,
  persona_id TEXT NOT NULL,
  text TEXT NOT NULL,
  language TEXT,
  trigger TEXT,                   -- event type that caused it
  beat_id TEXT,                   -- groups messages of one Director beat
  source TEXT NOT NULL,           -- banter | mock-llm | anthropic | ...
  role TEXT,                      -- chat.default | chat.keymoment
  reply_to INTEGER,               -- chat_messages.id this message answers (threads)
  addressed_to TEXT,              -- persona id or 'streamer'
  key_moment TEXT                 -- set when the Director promoted the beat (death, crash_streak, ...)
);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  ts REAL NOT NULL,
  type TEXT NOT NULL,
  salience REAL,
  data TEXT                       -- JSON
);

CREATE TABLE IF NOT EXISTS facts (
  id INTEGER PRIMARY KEY,
  subject TEXT NOT NULL,          -- streamer | persona:<id> | game
  text TEXT NOT NULL,
  confidence REAL DEFAULT 0.7,
  source_session TEXT,
  created_at REAL NOT NULL,
  last_used_at REAL,
  times_used INTEGER DEFAULT 0,
  forgotten INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS jokes (
  id INTEGER PRIMARY KEY,
  trigger TEXT NOT NULL,
  text TEXT NOT NULL,
  origin_session TEXT,
  created_at REAL NOT NULL,
  last_used_at REAL,
  times_used INTEGER DEFAULT 0,
  forgotten INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS moments (
  id INTEGER PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  ts REAL NOT NULL,
  title TEXT NOT NULL,
  reaction_score REAL DEFAULT 0,
  marked_by TEXT,                 -- user | director
  replay_saved INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS relationships (
  id INTEGER PRIMARY KEY,
  a TEXT NOT NULL,                -- persona id or 'streamer'
  b TEXT NOT NULL,
  dynamic TEXT NOT NULL,          -- short description, e.g. "argue about tacos"
  strength REAL DEFAULT 0.5,
  updated_at REAL NOT NULL,
  UNIQUE(a, b, dynamic)
);

CREATE TABLE IF NOT EXISTS persona_state (
  session_id TEXT NOT NULL REFERENCES sessions(id),
  persona_id TEXT NOT NULL,
  mood TEXT,
  last_spoke_at REAL,
  messages INTEGER DEFAULT 0,
  muted INTEGER DEFAULT 0,
  PRIMARY KEY (session_id, persona_id)
);

-- API/provider spend only. Electricity and other non-API costs are never written here.
CREATE TABLE IF NOT EXISTS spend_ledger (
  id TEXT PRIMARY KEY,            -- reservation id
  session_id TEXT,
  ts REAL NOT NULL,
  role TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  status TEXT NOT NULL,           -- reserved | settled | unknown | failed | local
  est_usd REAL NOT NULL DEFAULT 0,
  usd REAL NOT NULL DEFAULT 0,    -- amount that counts: estimate while reserved/unknown, actual once settled
  input_tokens INTEGER DEFAULT 0,
  cached_tokens INTEGER DEFAULT 0,
  cache_write_tokens INTEGER DEFAULT 0,
  output_tokens INTEGER DEFAULT 0,
  audio_seconds REAL DEFAULT 0,
  latency_ms INTEGER,
  simulated INTEGER NOT NULL DEFAULT 1,  -- 1 = mock provider (no real money), 0 = real provider
  pid INTEGER,                    -- process that made the reservation (crash recovery)
  updated_ts REAL,                -- last status change
  note TEXT                       -- failure reason / reconciliation note
);
CREATE INDEX IF NOT EXISTS idx_ledger_status ON spend_ledger(status);
CREATE INDEX IF NOT EXISTS idx_ledger_ts ON spend_ledger(ts);
CREATE INDEX IF NOT EXISTS idx_ledger_session ON spend_ledger(session_id);

CREATE TABLE IF NOT EXISTS settings_log (
  id INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  path TEXT NOT NULL,
  old_value TEXT,
  new_value TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS transcript_fts USING fts5(text, content='transcript_segments', content_rowid='id');
CREATE VIRTUAL TABLE IF NOT EXISTS chat_fts USING fts5(text, content='chat_messages', content_rowid='id');

CREATE TRIGGER IF NOT EXISTS transcript_ai AFTER INSERT ON transcript_segments BEGIN
  INSERT INTO transcript_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS chat_ai AFTER INSERT ON chat_messages BEGIN
  INSERT INTO chat_fts(rowid, text) VALUES (new.id, new.text);
END;
