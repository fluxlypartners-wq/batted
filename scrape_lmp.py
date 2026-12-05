"""Starterzy i kursy (Caliente) LMP z publicznego api.lmp.mx (to samo, z czego korzysta lmp.mx).
Pole boxScore = gamePk ze statsapi.mlb.com, więc łączymy po ID."""
import datetime as dt
import requests

BASE = "https://api.lmp.mx/3.0.0/scoreboard"
UA = {"User-Agent": "baseball-research/0.1"}


def _num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def fetch(days_back=1, days_ahead=3):
    now = dt.datetime.now(dt.timezone.utc)
    out = {}
    for off in range(-days_back, days_ahead + 1):
        d = now.date() + dt.timedelta(days=off)
        url = f"{BASE}/{d:%Y/%m/%d}"
        r = requests.get(url, timeout=20, headers=UA)
        r.raise_for_status()
        for g in r.json().get("response", []):
            pk = g.get("boxScore")
            if not pk:
                continue
            x = {"pitcher_source": url, "pitcher_checked_at": now.isoformat()}
            for side in ("home", "away"):
                x[f"{side}_pitcher"] = g.get(f"{side}ProbablePitcher") or None
                x[f"{side}_pitcher_id"] = g.get(f"{side}ProbablePitcherMlbid") or None
                x[f"{side}_pitcher_era"] = _num(g.get(f"{side}ProbablePitcherEra"))
            for b in g.get("bets") or []:
                a, h = _num((b.get("away") or {}).get("dec_prc")), _num((b.get("home") or {}).get("dec_prc"))
                if b.get("active") and a and h:
                    x["odds"] = {"book": b.get("name"), "label": b.get("title"), "away": a, "home": h,
                                 "source": url, "fetched_at": now.isoformat()}
                    break
            out[pk] = x
    return out
