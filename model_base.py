"""Model v2: Elo drużyn + jakość startera (ERA zaniżone do średniej ligi), osobno dla LIDOM, LMP, LVBP.
Starterzy z historii pochodzą z boxscore'ów statsapi (pierwszy pitcher meczu), cache w docs/data/starts.json.
Walk-forward: każdy mecz przewidywany przed aktualizacją ratingów i statystyk pitcherów.
Parametry stroimy na pierwszych 60% meczów, oceniamy na ostatnich 40%; zapisane w model_params.json
(przestrajane dopiero gdy liczba meczów wzrośnie 1,5x). Prognozy przed startem -> predictions_log.jsonl."""
import json, math, pathlib, time, datetime as dt, requests

SCHED = "https://statsapi.mlb.com/api/v1/schedule"
BOX = "https://statsapi.mlb.com/api/v1/game/{}/boxscore"
LEAGUES = {131: ("LIDOM", "Liga de Beisbol Dominicano"), 132: ("LMP", "Liga Mexicana del Pacifico"),
           135: ("LVBP", "Liga Venezuela Beisbol Profesional")}
VERSION = "elo-sp-v2"
BURN, PRIOR_IP, FETCH_CAP = 30, 20.0, 200
now = dt.datetime.now(dt.timezone.utc)
D = pathlib.Path("docs/data")


def clamp(p):
    return min(max(p, 0.25), 0.75)


def ip_float(x):
    w, _, f = str(x).partition(".")
    return int(w or 0) + int(f or 0) / 3


def history(lid):
    r = requests.get(SCHED, timeout=60, params={"sportId": 17, "leagueId": lid, "season": 2026, "startDate": "2026-10-01",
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
            seen[g["gamePk"]] = {"pk": g["gamePk"], "t": g["gameDate"], "away": a["team"]["id"], "home": h["team"]["id"],
                                 "hs": h["score"], "as": a["score"]}
    return sorted(seen.values(), key=lambda x: x["t"]), names


def start_line(pk):
    b = requests.get(BOX.format(pk), timeout=30)
    b.raise_for_status()
    b = b.json(); out = {}
    for side in ("home", "away"):
        t = b["teams"][side]; ids = t.get("pitchers") or []
        if not ids:
            return None
        st = ((t.get("players") or {}).get(f"ID{ids[0]}", {}).get("stats") or {}).get("pitching") or {}
        if st.get("inningsPitched") is None or st.get("earnedRuns") is None:
            return None
        out[side] = {"pid": ids[0], "ip": ip_float(st["inningsPitched"]), "er": int(st["earnedRuns"])}
    return out


def fill_starts(games, starts):
    n = 0
    for g in games:
        k = str(g["pk"])
        if k in starts or n >= FETCH_CAP:
            continue
        try:
            starts[k] = start_line(g["pk"]) or {"missing": True}
        except Exception:
            continue
        n += 1; time.sleep(0.2)
    return n


class Tab:
    def __init__(self):
        self.p, self.ip, self.er = {}, 0.0, 0.0

    def era(self, pid):
        lg = self.er / self.ip * 9 if self.ip >= 50 else 4.5
        ip, er = self.p.get(pid, (0.0, 0.0))
        return (er + PRIOR_IP * lg / 9) / (ip + PRIOR_IP) * 9

    def add(self, line):
        for s in ("home", "away"):
            ip, er = self.p.get(line[s]["pid"], (0.0, 0.0))
            self.p[line[s]["pid"]] = (ip + line[s]["ip"], er + line[s]["er"])
            self.ip += line[s]["ip"]; self.er += line[s]["er"]


def sp_adj(tab, c, hp, ap):
    return c * max(-4.0, min(4.0, tab.era(ap) - tab.era(hp))) if c and hp and ap else 0.0


def run(games, starts, K, H, c):
    R, tab, out = {}, Tab(), []
    for g in games:
        s = starts.get(str(g["pk"]))
        s = s if s and "home" in s else None
        rh, ra = R.get(g["home"], 1500.0), R.get(g["away"], 1500.0)
        adj = sp_adj(tab, c, s["home"]["pid"], s["away"]["pid"]) if s else 0.0
        p = clamp(1 / (1 + 10 ** (-(rh - ra + H + adj) / 400)))
        y = 1 if g["hs"] > g["as"] else 0
        out.append((p, y))
        R[g["home"]], R[g["away"]] = rh + K * (y - p), ra - K * (y - p)
        if s:
            tab.add(s)
    return R, tab, out


def metrics(pairs):
    n = len(pairs)
    ll = -sum(math.log(max(1e-9, p if y else 1 - p)) for p, y in pairs) / n
    return {"n": n, "logloss": round(ll, 4), "brier": round(sum((p - y) ** 2 for p, y in pairs) / n, 4),
            "accuracy": round(sum((p > 0.5) == bool(y) for p, y in pairs) / n, 3)}


def calibration(pairs):
    out = []
    for lo, hi in [(0, .45), (.45, .55), (.55, .65), (.65, 1.01)]:
        s = [(p, y) for p, y in pairs if lo <= p < hi]
        if s:
            out.append({"bin": f"{lo:.2f}-{min(hi, 1):.2f}", "n": len(s), "mean_p": round(sum(p for p, _ in s) / len(s), 3),
                        "observed": round(sum(y for _, y in s) / len(s), 3)})
    return out


def baseline_pairs(games):
    hw, out = 0, []
    for i, g in enumerate(games):
        y = 1 if g["hs"] > g["as"] else 0
        out.append(((hw + 1) / (i + 2), y)); hw += y
    return out


def tune(games, starts, split):
    best = best0 = None
    for K in (3, 5, 10, 20):
        for H in (0, 30, 60):
            for c in (0, 15, 30, 45, 70, 100):
                ll = metrics(run(games, starts, K, H, c)[2][BURN:split])["logloss"]
                if best is None or ll < best[0]:
                    best = (ll, K, H, c)
                if c == 0 and (best0 is None or ll < best0[0]):
                    best0 = (ll, K, H)
    return best, best0


leagues, preds, errors = {}, {}, []
latest = json.loads((D / "latest.json").read_text(encoding="utf-8"))
starts = json.loads((D / "starts.json").read_text(encoding="utf-8")) if (D / "starts.json").exists() else {}
pf = D / "model_params.json"
params = json.loads(pf.read_text(encoding="utf-8")) if pf.exists() else {}
for lid, (name, lname) in LEAGUES.items():
    try:
        games, names = history(lid)
        fetched = fill_starts(games, starts)
        n = len(games)
        if n < BURN + 60:
            leagues[name] = {"status": "za_malo_danych", "games": n}; continue
        split = int(n * 0.6)
        cover = sum(1 for g in games if starts.get(str(g["pk"]), {}).get("home")) / n
        pr = params.get(name)
        if not pr or pr.get("prelim") or n >= 1.5 * pr["tuned_n"]:
            best, best0 = tune(games, starts, split)
            _, K, H, c = best
            with_ll = metrics(run(games, starts, K, H, c)[2][split:])["logloss"]
            without_ll = metrics(run(games, starts, best0[1], best0[2], 0)[2][split:])["logloss"]
            if not (c > 0 and with_ll < without_ll - 0.002):
                K, H, c = best0[1], best0[2], 0
            pr = params[name] = {"K": K, "H": H, "c": c, "tuned_n": n, "prelim": cover < 0.95}
        K, H, c = pr["K"], pr["H"], pr["c"]
        R, tab, out = run(games, starts, K, H, c)
        no_sp = metrics(run(games, starts, K, H, 0)[2][split:])
        test, base = metrics(out[split:]), metrics(baseline_pairs(games)[split:])
        ok = test["n"] >= 60 and test["logloss"] < base["logloss"] - 0.01
        home_rate = (sum(1 for g in games if g["hs"] > g["as"]) + 1) / (n + 2)
        leagues[name] = {"status": "ok" if ok else "brak_przewagi_nad_srednia", "games": n, "params": pr,
                         "starts_coverage": round(cover, 2), "test": test, "test_bez_startera": no_sp, "baseline": base,
                         "calibration_test": calibration(out[split:]), "home_win_rate": round(home_rate, 3), "boxscores_pobrane_teraz": fetched}
        for g in latest["games"]:
            if g.get("league") != lname or g["state"] != "Preview" or g["away"] not in names or g["home"] not in names:
                continue
            if "All-Stars" in g["home"] or "All-Stars" in g["away"]:
                continue
            hp, ap = g.get("home_pitcher_id"), g.get("away_pitcher_id")
            adj = sp_adj(tab, c, hp, ap)
            rh, ra = R.get(names[g["home"]], 1500.0), R.get(names[g["away"]], 1500.0)
            p = clamp(1 / (1 + 10 ** (-(rh - ra + H + adj) / 400))) if ok else home_rate
            e = {"league": name, "start_utc": g["start_utc"], "away": g["away"], "home": g["home"], "p_home": round(p, 3),
                 "p_away": round(1 - p, 3), "fair_home": round(1 / p, 2), "fair_away": round(1 / (1 - p), 2),
                 "model_status": leagues[name]["status"], "pitchers_used": bool(adj),
                 "starter_adj_elo": round(adj, 1), "p_base": round(home_rate, 3)}
            if c and hp and ap:
                e["sp_era_shrunk"] = {"home": round(tab.era(hp), 2), "away": round(tab.era(ap), 2)}
            preds[str(g["gamePk"])] = e
    except Exception as e:
        errors.append({"league": name, "error": str(e)})

(D / "starts.json").write_text(json.dumps(starts), encoding="utf-8")
pf.write_text(json.dumps(params), encoding="utf-8")
(D / "predictions.json").write_text(json.dumps({
    "model": VERSION, "created_at": now.isoformat(), "data_cutoff": latest["fetched_at"], "leagues": leagues,
    "predictions": preds, "errors": errors,
    "note": "Ocena na ostatnich 40% meczów, parametry strojone na pierwszych 60%. Nie jest dowodem przewagi nad rynkiem."},
    ensure_ascii=False), encoding="utf-8")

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
print({k: (v.get("status"), v.get("params")) for k, v in leagues.items()}, len(preds), "prognoz", errors)
