-- D1 schema for the leaderboard Worker. Safe to run more than once.
-- One best score per player per game mode. Daily boards use mode "daily-YYYY-MM-DD".
CREATE TABLE IF NOT EXISTS game_scores (
  game TEXT NOT NULL,
  mode TEXT NOT NULL,
  player TEXT NOT NULL,      -- random id the game generates and keeps in localStorage
  name TEXT NOT NULL,        -- display name, already filtered by the Worker
  score INTEGER NOT NULL,
  at TEXT NOT NULL,          -- ISO time of the best score; earlier wins a tie
  PRIMARY KEY (game, mode, player)
);
CREATE INDEX IF NOT EXISTS idx_game_scores_rank ON game_scores (game, mode, score DESC, at);

-- Light abuse guard: posts per salted, daily IP hash. Old days can be deleted at any time.
CREATE TABLE IF NOT EXISTS ip_posts (
  day TEXT NOT NULL,
  ip TEXT NOT NULL,
  n INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (day, ip)
);
