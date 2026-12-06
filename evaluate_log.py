"""Rozlicza prognozy z predictions_log.jsonl (zapisane PRZED startem) na zakończonych meczach z results.json.
Porównuje model ze średnią gospodarza (p_base). Zapis: docs/data/track_record.json."""
import json, math, pathlib, datetime as dt

D = pathlib.Path("docs/data")
now = dt.datetime.now(dt.timezone.utc)


def rd(name, default):
    p = D / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def t(x):
    return dt.datetime.fromisoformat(x.replace("Z", "+00:00"))


log = [json.loads(l) for l in (D / "predictions_log.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()] \
    if (D / "predictions_log.jsonl").exists() else []
res, pred = rd("results.json", {}), rd("predictions.json", {})
hr = {k: v.get("home_win_rate", 0.54) for k, v in pred.get("leagues", {}).items()}
last = {}
for r in log:
    if t(r["logged_at"]) < t(r["start_utc"]) and (r["gamePk"] not in last or r["logged_at"] > last[r["gamePk"]]["logged_at"]):
        last[r["gamePk"]] = r
rows, open_n = [], 0
for pk, r in last.items():
    x = res.get(pk)
    if not x or x.get("void") or x.get("home_runs") is None or x["home_runs"] == x["away_runs"]:
        open_n += 1 if not x else 0
        continue
    pb = r.get("p_base") or hr.get(r["league"], 0.54)
    rows.append({"pk": pk, "league": r["league"], "away": r["away"], "home": r["home"], "start_utc": r["start_utc"],
                 "p": r["p_home"], "pb": pb, "y": 1 if x["home_runs"] > x["away_runs"] else 0,
                 "status": r.get("model_status")})


def ll(p, y):
    return -math.log(max(1e-9, p if y else 1 - p))


def summ(rs):
    n = len(rs)
    if not n:
        return {"n": 0}
    d = [ll(r["pb"], r["y"]) - ll(r["p"], r["y"]) for r in rs]
    m = sum(d) / n
    se = (sum((x - m) ** 2 for x in d) / (n - 1)) ** 0.5 / n ** 0.5 if n > 1 else None
    f = lambda key: round(sum(ll(r[key], r["y"]) for r in rs) / n, 4)
    b = lambda key: round(sum((r[key] - r["y"]) ** 2 for r in rs) / n, 4)
    a = lambda key: round(sum((r[key] > 0.5) == bool(r["y"]) for r in rs) / n, 3)
    return {"n": n, "model": {"logloss": f("p"), "brier": b("p"), "accuracy": a("p")},
            "baseline": {"logloss": f("pb"), "brier": b("pb"), "accuracy": a("pb")},
            "przewaga_logloss": round(m, 4), "blad_standardowy": round(se, 4) if se else None}


by = {}
for r in rows:
    by.setdefault(r["league"], []).append(r)
out = {"updated": now.isoformat(), "pierwszy_wpis": min((r["logged_at"] for r in log), default=None),
       "razem": summ(rows), "ligi": {k: summ(v) for k, v in by.items()}, "otwarte": open_n,
       "ostatnie": [{k: r[k] for k in ("league", "away", "home", "start_utc", "p", "pb", "y")}
                    for r in sorted(rows, key=lambda r: r["start_utc"], reverse=True)[:30]],
       "uwaga": "Prognozy zapisane przed startem. Przewaga > 0 = lepiej niż średnia gospodarza; "
                "wiarygodna dopiero gdy |przewaga| > 2 błędy standardowe i n >= 100."}
(D / "track_record.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
print(out["razem"], "otwarte:", open_n)
