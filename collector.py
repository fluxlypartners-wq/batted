"""Zbiera terminarz + probable pitchers + info o składach ze statsapi.mlb.com.
Zapisuje docs/data/latest.json oraz niezmienną migawkę docs/data/snapshots/<UTC>.json
(migawki = podstawa uczciwego backtestu). Błędy są zapisywane, nic nie jest zmyślane."""
import json, pathlib, datetime as dt, time, requests

B = "https://statsapi.mlb.com/api/v1"
cfg = json.load(open("config.json"))
now = dt.datetime.now(dt.timezone.utc)
start, end = now.date() - dt.timedelta(days=2), now.date() + dt.timedelta(days=cfg["days_ahead"])
games, errors, results = [], [], {}

for sid in cfg["sportIds"]:
    url = f"{B}/schedule"
    try:
        r = requests.get(url, timeout=20, params={
            "sportId": sid, "startDate": start.isoformat(), "endDate": end.isoformat(),
            "hydrate": "probablePitcher,team,venue,lineups,linescore"})
        r.raise_for_status()
        for day in r.json().get("dates", []):
            for g in day["games"]:
                a, h = g["teams"]["away"], g["teams"]["home"]
                pp = lambda t: (t.get("probablePitcher") or {}).get("fullName")
                st, ab = g["status"]["detailedState"], g["status"]["abstractGameState"]
                inn = (g.get("linescore") or {}).get("innings", [])
                if st.startswith(("Postponed", "Cancel")) or ab == "Final":
                    r5 = lambda side: sum((i.get(side) or {}).get("runs", 0) for i in inn[:5]) if len(inn) >= 5 else None
                    results[str(g["gamePk"])] = {
                        "state": st, "void": st.startswith(("Postponed", "Cancel")),
                        "away": a["team"]["name"], "home": h["team"]["name"],
                        "away_runs": a.get("score"), "home_runs": h.get("score"),
                        "innings": len(inn), "f5_away": r5("away"), "f5_home": r5("home"),
                        "settled_from": r.url, "fetched_at": now.isoformat()}
                games.append({
                    "gamePk": g["gamePk"], "sportId": sid, "start_utc": g["gameDate"],
                    "status": st, "state": ab,
                    "away": a["team"]["name"], "home": h["team"]["name"],
                    "away_pitcher": pp(a), "home_pitcher": pp(h),
                    "lineups_posted": bool(g.get("lineups")),
                    "venue": (g.get("venue") or {}).get("name"),
                    "league": (h["team"].get("league") or {}).get("name"),
                    "source": r.url, "fetched_at": now.isoformat()})
    except Exception as e:
        errors.append({"sportId": sid, "error": str(e), "at": now.isoformat()})
    time.sleep(0.5)

payload = {"fetched_at": now.isoformat(), "sportIds": cfg["sportIds"],
           "games": games, "errors": errors}
d = pathlib.Path("docs/data"); (d / "snapshots").mkdir(parents=True, exist_ok=True)
txt = json.dumps(payload, ensure_ascii=False)
(d / "latest.json").write_text(txt, encoding="utf-8")
(d / "snapshots" / (now.strftime("%Y%m%dT%H%M%SZ") + ".json")).write_text(txt, encoding="utf-8")
rp = d / "results.json"
old = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {}
old.update(results)
rp.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
print(f"{len(games)} meczów, {len(errors)} błędów")
