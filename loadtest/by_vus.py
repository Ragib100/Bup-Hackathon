# Latency per VU level from a k6 CSV export: python3 loadtest/by_vus.py timeline.csv
import csv, sys, statistics
def pct(xs, p):
    xs = sorted(xs); return xs[min(len(xs)-1, int(round(p/100*(len(xs)-1))))]
vus, reqs = {}, []
for r in csv.DictReader(open(sys.argv[1])):
    t = int(r["timestamp"])
    if r["metric_name"] == "vus": vus[t] = max(vus.get(t, 0), int(float(r["metric_value"])))
    elif r["metric_name"] == "http_req_duration" and "/api/auth" not in r["url"] : reqs.append((t, float(r["metric_value"])))
ts = sorted(vus)
def vu_at(t):
    best = ts[0]
    for x in ts:
        if x <= t: best = x
        else: break
    return vus[best]
B = [(1,10,"1–10"),(11,25,"11–25"),(26,50,"26–50"),(51,75,"51–75"),(76,99,"76–99 (ramp)"),(100,100,"100 (hold)")]
rows = {b[2]: [] for b in B}; secs = {b[2]: set() for b in B}
for t, d in reqs:
    v = vu_at(t)
    for lo, hi, name in B:
        if lo <= v <= hi: rows[name].append(d); secs[name].add(t)
print("| VUs | requests | req/s | avg | p50 | p95 | p99 | max |\n|---|---|---|---|---|---|---|---|")
for _, _, n in B:
    x = rows[n]
    if x: print(f"| {n} | {len(x)} | {len(x)/max(1,len(secs[n])):.0f} | {statistics.mean(x):.1f} ms | {pct(x,50):.1f} ms | {pct(x,95):.1f} ms | {pct(x,99):.1f} ms | {max(x):.0f} ms |")
