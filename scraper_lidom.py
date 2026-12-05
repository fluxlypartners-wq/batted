"""Starterzy LIDOM: dokładnie to zapytanie, którego używa lidom.com/estadisticas
(statsapi.mlb.com, leagueId=131, hydrate=probablePitchers). Pole 'Por anunciar' = brak wartości."""
import datetime as dt
import requests

URL = "https://statsapi.mlb.com/api/v1/schedule"


def fetch(days_ahead=3):
    now = dt.datetime.now(dt.timezone.utc)
    start, end = now.date(), now.date() + dt.timedelta(days=days_ahead)
    params = {"sportId": 17, "leagueId": 131, "language": "es", "startDate": start.isoformat(),
              "endDate": end.isoformat(), "hydrate": "probablePitchers,probablePitcher,team,venue"}
    r = requests.get(URL, params=params, timeout=20, headers={"User-Agent": "baseball-research/0.1"})
    r.raise_for_status()
    out = {}
    for day in r.json().get("dates", []):
        for g in day["games"]:
            x = {"pitcher_source": r.url, "pitcher_checked_at": now.isoformat()}
            for side in ("home", "away"):
                p = (g["teams"][side].get("probablePitcher") or {})
                x[f"{side}_pitcher"] = p.get("fullName")
                x[f"{side}_pitcher_id"] = p.get("id")
            out[g["gamePk"]] = x
    return out
