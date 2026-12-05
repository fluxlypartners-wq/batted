"""Starterzy (probables) i prognoza pogody LVBP z tujonron.com (dostawca statystyk stats.lvbp.com).
game_pk w tym źródle = gamePk ze statsapi.mlb.com, więc łączymy po ID."""
import requests

URL = "https://tujonron.com/live/scoreboard.json"


def fetch():
    r = requests.get(URL, timeout=20, headers={"User-Agent": "baseball-research/0.1"})
    r.raise_for_status()
    j = r.json()
    made = (j.get("info") or {}).get("created_at")
    out = {}
    for g in j.get("games", []):
        out[g["game_pk"]] = {
            "home_pitcher": g.get("home_probable"), "home_pitcher_id": g.get("home_probable_id"),
            "away_pitcher": g.get("away_probable"), "away_pitcher_id": g.get("away_probable_id"),
            "weather": g.get("weather"), "game_time_local": g.get("game_time"),
            "pitcher_source": URL, "source_created_at": made}
    return out
