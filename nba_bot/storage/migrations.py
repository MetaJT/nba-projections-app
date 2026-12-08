"""Ordered schema migrations, tracked with PRAGMA user_version.

Later tickets append to MIGRATIONS. Existing migrations are never edited.
"""

import sqlite3

# A migration must not contain its own BEGIN or COMMIT: apply_migrations wraps each one
# in a transaction.
MIGRATIONS: list[str] = [
    # 1: reference data and fetch log
    """
    CREATE TABLE teams (
        team_id INTEGER PRIMARY KEY,
        abbr TEXT NOT NULL,
        name TEXT NOT NULL
    );
    CREATE TABLE players (
        player_id INTEGER PRIMARY KEY,
        full_name TEXT NOT NULL,
        team_id INTEGER NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE fetch_log (
        resource TEXT PRIMARY KEY,
        fetched_at TEXT NOT NULL
    );
    """,
    # 2: schedule and player game logs
    """
    CREATE TABLE games (
        game_id TEXT PRIMARY KEY,
        season TEXT NOT NULL,
        game_date TEXT NOT NULL,
        tipoff_utc TEXT NOT NULL,
        home_team_id INTEGER NOT NULL,
        away_team_id INTEGER NOT NULL,
        status TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX idx_games_tipoff_utc ON games (tipoff_utc);
    CREATE INDEX idx_games_game_date ON games (game_date);
    CREATE TABLE player_game_logs (
        game_id TEXT NOT NULL,
        player_id INTEGER NOT NULL,
        team_id INTEGER NOT NULL,
        opponent_team_id INTEGER NOT NULL,
        season TEXT NOT NULL,
        game_date TEXT NOT NULL,
        is_home INTEGER NOT NULL,
        minutes REAL NOT NULL,
        pts INTEGER NOT NULL,
        reb INTEGER NOT NULL,
        ast INTEGER NOT NULL,
        oreb INTEGER NOT NULL,
        dreb INTEGER NOT NULL,
        fgm INTEGER NOT NULL,
        fga INTEGER NOT NULL,
        fg3m INTEGER NOT NULL,
        fg3a INTEGER NOT NULL,
        ftm INTEGER NOT NULL,
        fta INTEGER NOT NULL,
        stl INTEGER NOT NULL,
        blk INTEGER NOT NULL,
        tov INTEGER NOT NULL,
        pf INTEGER NOT NULL,
        plus_minus INTEGER NOT NULL,
        PRIMARY KEY (game_id, player_id)
    );
    CREATE INDEX idx_player_game_logs_player_date ON player_game_logs (player_id, game_date);
    """,
    # 3: daily team stats snapshots
    """
    CREATE TABLE team_stats (
        season TEXT NOT NULL,
        team_id INTEGER NOT NULL,
        as_of_date TEXT NOT NULL,
        games_played INTEGER NOT NULL,
        pace REAL NOT NULL,
        def_rating REAL NOT NULL,
        opp_pts_per100 REAL NOT NULL,
        opp_reb_per100 REAL NOT NULL,
        opp_ast_per100 REAL NOT NULL,
        saved_at TEXT NOT NULL,
        PRIMARY KEY (season, team_id, as_of_date)
    );
    """,
    # 4: status snapshots, projections, results
    """
    CREATE TABLE player_status_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        player_id INTEGER NOT NULL,
        game_id TEXT NOT NULL,
        level TEXT NOT NULL,
        detail TEXT NULL,
        source TEXT NOT NULL,
        fetched_at TEXT NOT NULL
    );
    CREATE TABLE projections (
        projection_id INTEGER PRIMARY KEY AUTOINCREMENT,
        game_id TEXT NOT NULL,
        player_id INTEGER NOT NULL,
        model_name TEXT NOT NULL,
        model_version TEXT NOT NULL,
        pts REAL NOT NULL,
        reb REAL NOT NULL,
        ast REAL NOT NULL,
        expected_minutes REAL NOT NULL,
        details_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (game_id, player_id, model_name)
    );
    CREATE TABLE projection_results (
        projection_id INTEGER PRIMARY KEY REFERENCES projections (projection_id),
        did_play INTEGER NOT NULL,
        actual_minutes REAL NULL,
        actual_pts INTEGER NULL,
        actual_reb INTEGER NULL,
        actual_ast INTEGER NULL,
        err_pts REAL NULL,
        err_reb REAL NULL,
        err_ast REAL NULL,
        evaluated_at TEXT NOT NULL
    );
    """,
    # 5: posts
    """
    CREATE TABLE posts (
        post_key TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        game_id TEXT NULL,
        player_id INTEGER NULL,
        eval_date TEXT NULL,
        projection_id INTEGER NULL,
        content TEXT NOT NULL,
        status TEXT NOT NULL,
        run_id TEXT NOT NULL,
        claimed_at TEXT NOT NULL,
        sent_at TEXT NULL,
        failed_at TEXT NULL,
        discord_message_id TEXT NULL,
        error TEXT NULL
    );
    CREATE INDEX idx_posts_run_status ON posts (run_id, status);
    """,
    # 6: player positions and the league-wide log index
    """
    CREATE TABLE player_positions (
        player_id INTEGER PRIMARY KEY,
        position_raw TEXT NOT NULL,
        groups TEXT NOT NULL,
        season TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX idx_player_game_logs_season_date ON player_game_logs (season, game_date);
    """,
]


def apply_migrations(conn: sqlite3.Connection) -> None:
    """Apply, in order, every migration above the database's user_version."""
    current = int(conn.execute("PRAGMA user_version").fetchone()[0])
    for index in range(current, len(MIGRATIONS)):
        conn.executescript(
            f"BEGIN;\n{MIGRATIONS[index]}\nPRAGMA user_version = {index + 1};\nCOMMIT;"
        )
