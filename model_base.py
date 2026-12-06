"""Model bazowy: siła drużyn (Elo + przewaga gospodarza) osobno dla LIDOM, LMP, LVBP.
NIE uwzględnia pitcherów. Walk-forward: każdy mecz przewidywany przed aktualizacją ratingów.
Zapisuje docs/data/predictions.json oraz dopisuje do docs/data/predictions_log.jsonl (tylko mecze przed startem)."""
import json, math, pathlib, datetime as dt, requests

URL = "https://statsapi.mlb.com/api/v1/schedule"
LEAGUES = {131: "LIDOM", 132: "LMP", 135: "LVBP"}
VERSION = "elo-v1"
BURN = 30
now = dt.datetime.now(dt.timezone.utc)
D = pathlib.Path("docs/data")


def history(lid):
    r = requests.get(URL, timeout=60, params={"sportId": 17, "leagueId": lid, "season": 2026, "startDate": "2026-10-01",
                                              "endDate": now.date().isoformat(), "hydrate": "team"})
    r.raise_for_status()
    seen, names = {}, {}
    for d in r.json().get("dates", []):
        for g in d["games"]:
            a, h = g["teams"]["away"], g["teams"]["home"]
            names[a["team"]["name"]] = a["team"]["id"]; names[h["team"]["name"]] = h["team"]["id"]
            if g.get("gameType") != "R" or g["status"]["abstractGameState"] != "Final":
                continue
            if a.get("score") is None or h.get("score") is None or a["score"] == h["score"]:
                continue
            seen[g["gamePk"]] = {"t": g["gameDate"], "away": a["team"]["id"], "home": h["team"]["id"],
                                 "hs": h["score"], "as": a["score"]}
    return sorted(seen.values(), key=lambda x: x["t"]), names


def run(games, K, H):
    R, out = {}, []
    for g in games:
        rh, ra = R.get(g["home"], 1500.0), R.get(g["away"], 1500.0)
        p = min(max(1 / (1 + 10 ** (-(rh - ra + H) / 400)), 0.25), 0.75)
        y = 1 if g["hs"] > g["as"] else 0
        out.append((p, y))
        R[g["home"]], R[g["away"]] = rh + K * (y - p), ra - K * (y - p)
    return R, out


def metrics(pairs):
    n = len(pairs)
    ll = -sum(math.log(max(1e-9, p if y else 1 - p)) for p, y in pairs) / n
    br = sum((p - y) ** 2 for p, y in pairs) / n
    acc = sum((p > 0.5) == bool(y) for p, y in pairs) / n
    return {"n": n, "logloss": round(ll, 4), "brier": round(br, 4), "accuracy": round(acc, 3)}


def calibration(pairs):
    bins = [(0, .45), (.45, .55), (.55, .65), (.65, 1.01)]
    out = []
    for lo, hi in bins:
        s = [(p, y) for p, y in pairs if lo <= p < hi]
        if s:
            out.append({"bin": f"{lo:.2f}-{min(hi, 1):.2f}", "n": len(s),
                        "mean_p": round(sum(p for p, _ in s) / len(s), 3), "observed": round(sum(y for _, y in s) / len(s), 3)})
    return out


def baseline_pairs(games):
    hw, out = 0, []
    for i, g in enumerate(games):
        p = (hw + 1) / (i + 2); y = 1 if g["hs"] > g["as"] else 0
        out.append((p, y)); hw += y
    return out


leagues, preds, errors = {}, {}, []
latest = json.loads((D / "latest.json").read_text(encoding="utf-8"))
for lid, name in LEAGUES.items():
    try:
        games, names = history(lid)
        if len(games) < BURN + 20:
            leagues[name] = {"status": "za_malo_danych", "games": len(games)}; continue
        best = None
        for K in (10, 20, 30):
            for H in (0, 30, 60):
                _, out = run(games, K, H)
                m = metrics(out[BURN:])
                if best is None or m["logloss"] < best[0]["logloss"]:
                    best = (m, K, H)
        m, K, H = best
        R, out = run(games, K, H)
        base = metrics(baseline_pairs(games)[BURN:])
        ok = m["logloss"] < base["logloss"]
        home_rate = (sum(1 for g in games if g["hs"] > g["as"]) + 1) / (len(games) + 2)
        leagues[name] = {"status": "ok" if ok else "brak_przewagi_nad_srednia", "games": len(games), "K": K, "home_adv": H,
                         "model": m, "baseline": base, "calibration": calibration(out[BURN:]), "home_win_rate": round(home_rate, 3)}
        for g in latest["games"]:
            if g.get("league") and g["state"] == "Preview" and g["away"] in names and g["home"] in names and \
                    {"LIDOM": "Liga de Beisbol Dominicano", "LMP": "Liga Mexicana del Pacifico",
                     "LVBP": "Liga Venezuela Beisbol Profesional"}[name] == g["league"] and "All-Stars" not in g["home"]:
                rh, ra = R.get(names[g["home"]], 1500.0), R.get(names[g["away"]], 1500.0)
                p = min(max(1 / (1 + 10 ** (-(rh - ra + H) / 400)), 0.25), 0.75) if ok else home_rate
                preds[str(g["gamePk"])] = {"league": name, "start_utc": g["start_utc"], "away": g["away"], "home": g["home"],
                                           "p_home": round(p, 3), "p_away": round(1 - p, 3),
                                           "fair_home": round(1 / p, 2), "fair_away": round(1 / (1 - p), 2),
                                           "model_status": leagues[name]["status"], "pitchers_used": False}
    except Exception as e:
        errors.append({"league": name, "error": str(e)})

out = {"model": VERSION, "created_at": now.isoformat(), "data_cutoff": latest["fetched_at"], "leagues": leagues,
       "predictions": preds, "errors": errors,
       "note": "Model bazowy bez pitcherów. Nie jest dowodem przewagi nad rynkiem."}
(D / "predictions.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")

# dziennik niezmienny: tylko mecze przed startem, wpis przy nowej prognozie lub zmianie >= 1 pp
logp = D / "predictions_log.jsonl"
last = {}
if logp.exists():
    for line in logp.read_text(encoding="utf-8").splitlines():
        r = json.loads(line); last[r["gamePk"]] = r["p_home"]
with logp.open("a", encoding="utf-8") as f:
    for pk, p in preds.items():
        if dt.datetime.fromisoformat(p["start_utc"].replace("Z", "+00:00")) > now and \
                (pk not in last or abs(last[pk] - p["p_home"]) >= 0.01):
            f.write(json.dumps({"gamePk": pk, "logged_at": now.isoformat(), "model": VERSION, **p}, ensure_ascii=False) + "\n")
print({k: v.get("status") for k, v in leagues.items()}, len(preds), "prognoz", errors)
