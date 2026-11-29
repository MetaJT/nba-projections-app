"""EspnStatusProvider: player injury status from ESPN's public NBA injuries JSON.

This is the only module that calls ESPN (decision D1). It never raises from
``get_statuses``: if ESPN cannot be reached or its body is unusable, every requested player
is ``UNKNOWN`` so a status outage never blocks posting (decision D3).
"""

import logging
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any, Final

import requests

from nba_bot.clock import Clock
from nba_bot.config import TrackedPlayer
from nba_bot.domain import PlayerStatus, StatusLevel
from nba_bot.providers.base import ProviderError

ESPN_INJURIES_URL: Final = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
SOURCE: Final = "espn"

logger = logging.getLogger(__name__)

# ESPN status text -> level. Any other text maps to UNKNOWN.
STATUS_MAP: Final[dict[str, StatusLevel]] = {
    "Out": StatusLevel.OUT,
    "Doubtful": StatusLevel.DOUBTFUL,
    "Questionable": StatusLevel.QUESTIONABLE,
    "Day-To-Day": StatusLevel.QUESTIONABLE,
    "Probable": StatusLevel.PROBABLE,
}

# Most severe first. AVAILABLE is never matched, so it has no place here.
_SEVERITY: Final[tuple[StatusLevel, ...]] = (
    StatusLevel.OUT,
    StatusLevel.DOUBTFUL,
    StatusLevel.QUESTIONABLE,
    StatusLevel.PROBABLE,
    StatusLevel.UNKNOWN,
)


def normalize_name(name: str) -> str:
    """Strip accents, casefold and trim, so 'Luka Dončić' equals ' luka doncic '."""
    decomposed = unicodedata.normalize("NFKD", name)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped.casefold().strip()


def build_detail(details: object) -> str | None:
    """Join side, type and detail into one phrase, or None when there are no words."""
    if not isinstance(details, Mapping):
        return None
    words: list[str] = []
    for key in ("side", "type", "detail"):
        value = details.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        if key == "side" and value.strip() == "Not Specified":
            continue
        words.append(value.strip())
    if not words:
        return None
    text = " ".join(words)
    return text[0] + text[1:].lower()


def _level_for(status: object) -> StatusLevel:
    if isinstance(status, str):
        return STATUS_MAP.get(status.strip(), StatusLevel.UNKNOWN)
    return StatusLevel.UNKNOWN


def _entries(raw: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """All entry objects in document order; non-object teams and entries are skipped."""
    entries: list[Mapping[str, Any]] = []
    for team in raw["injuries"]:
        if not isinstance(team, Mapping):
            continue
        team_entries = team["injuries"]
        for entry in team_entries:
            if isinstance(entry, Mapping):
                entries.append(entry)
    return entries


def _athlete_name(entry: Mapping[str, Any]) -> str | None:
    athlete = entry.get("athlete")
    if not isinstance(athlete, Mapping):
        return None
    name = athlete.get("displayName")
    return name if isinstance(name, str) else None


def parse_injuries(
    raw: Mapping[str, Any], players: Sequence[TrackedPlayer], fetched_at: datetime
) -> dict[int, PlayerStatus]:
    """Turn ESPN's injuries JSON into one PlayerStatus per requested player.

    Raises ProviderError (and nothing else) when ``raw`` is not an object or has no
    ``"injuries"`` list.
    """
    if not isinstance(raw, Mapping) or not isinstance(raw.get("injuries"), list):
        raise ProviderError("espn: malformed response: no top-level 'injuries' list")
    try:
        entries = _entries(raw)
        wanted = {p.id: {normalize_name(n) for n in p.status_names} for p in players}
        best: dict[int, tuple[int, StatusLevel, str | None]] = {}
        for entry in entries:
            name = _athlete_name(entry)
            if name is None:
                continue
            normalized = normalize_name(name)
            level = _level_for(entry.get("status"))
            rank = _SEVERITY.index(level)
            for player_id, names in wanted.items():
                if normalized not in names:
                    continue
                current = best.get(player_id)
                if current is None or rank < current[0]:
                    best[player_id] = (rank, level, build_detail(entry.get("details")))
        result: dict[int, PlayerStatus] = {}
        for player in players:
            found = best.get(player.id)
            level, detail = (found[1], found[2]) if found else (StatusLevel.AVAILABLE, None)
            result[player.id] = PlayerStatus(
                player_id=player.id,
                level=level,
                detail=detail,
                source=SOURCE,
                fetched_at=fetched_at,
            )
        return result
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ProviderError(f"espn: malformed response: {exc!r}") from exc


class EspnStatusProvider:
    def __init__(
        self,
        clock: Clock,
        session: requests.Session | None = None,
        timeout_s: float = 15.0,
    ) -> None:
        self._clock = clock
        self._session = session if session is not None else requests.Session()
        self._timeout_s = timeout_s

    def fetch_injuries(self) -> dict[str, Any]:
        """One GET of the ESPN injuries JSON; no retries. Raises ProviderError on failure."""
        try:
            response = self._session.get(ESPN_INJURIES_URL, timeout=self._timeout_s)
            response.raise_for_status()
            body: dict[str, Any] = response.json()
        except requests.exceptions.RequestException as exc:
            raise ProviderError(f"espn: request failed: {exc!r}") from exc
        except ValueError as exc:
            raise ProviderError(f"espn: body is not JSON: {exc!r}") from exc
        return body

    def get_statuses(
        self, players: Sequence[TrackedPlayer], game_date: date
    ) -> dict[int, PlayerStatus]:
        """Return a status for every requested player; never raises.

        ``game_date`` is ignored: ESPN's list is current, not per date.
        """
        failure: ProviderError | None = None
        raw: dict[str, Any] = {}
        try:
            raw = self.fetch_injuries()
        except ProviderError as exc:
            failure = exc
        fetched_at = self._clock.now()
        if failure is None:
            try:
                return parse_injuries(raw, players, fetched_at)
            except ProviderError as exc:
                failure = exc
        logger.warning("ESPN status unavailable, all players UNKNOWN: %s", failure)
        return {
            p.id: PlayerStatus(
                player_id=p.id,
                level=StatusLevel.UNKNOWN,
                detail=None,
                source=SOURCE,
                fetched_at=fetched_at,
            )
            for p in players
        }
