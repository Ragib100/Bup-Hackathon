# Latency by number of virtual users (SA-07)
From k6 `--out csv`, each request grouped by the VU count in that second. Made by `loadtest/by_vus.py`.

## baseline
| VUs | requests | req/s | avg | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|---|
| 1–10 | 190 | 16 | 2.0 ms | 1.0 ms | 4.2 ms | 20.7 ms | 52 ms |
| 11–25 | 251 | 63 | 1.6 ms | 0.9 ms | 5.0 ms | 14.4 ms | 19 ms |
| 26–50 | 954 | 119 | 7.7 ms | 2.8 ms | 20.2 ms | 84.6 ms | 114 ms |
| 51–75 | 1137 | 190 | 12.8 ms | 7.9 ms | 32.9 ms | 104.1 ms | 110 ms |
| 76–99 (ramp) | 1490 | 248 | 32.3 ms | 25.3 ms | 114.0 ms | 125.7 ms | 151 ms |
| 100 (hold) | 2659 | 266 | 34.7 ms | 28.4 ms | 112.9 ms | 209.9 ms | 227 ms |

## latency
| VUs | requests | req/s | avg | p50 | p95 | p99 | max |
|---|---|---|---|---|---|---|---|
| 1–10 | 195 | 18 | 1.5 ms | 1.0 ms | 1.8 ms | 3.9 ms | 47 ms |
| 11–25 | 279 | 56 | 1.2 ms | 0.8 ms | 1.8 ms | 13.3 ms | 21 ms |
| 26–50 | 807 | 115 | 2.8 ms | 1.2 ms | 5.6 ms | 71.6 ms | 84 ms |
| 51–75 | 1262 | 180 | 2.8 ms | 2.0 ms | 7.3 ms | 8.4 ms | 19 ms |
| 76–99 (ramp) | 1612 | 269 | 12.0 ms | 3.6 ms | 47.0 ms | 114.4 ms | 115 ms |
| 100 (hold) | 2814 | 281 | 16.3 ms | 14.0 ms | 41.5 ms | 104.2 ms | 110 ms |
