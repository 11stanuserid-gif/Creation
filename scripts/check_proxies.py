#!/usr/bin/env python3
"""Proxy health check — har proxy se public IP pucho, latency naapo.

Usage:
    python scripts/check_proxies.py                 # data/proxies.txt use karega
    python scripts/check_proxies.py -f proxies.txt  # apni file
    python scripts/check_proxies.py --concurrency 10
    python scripts/check_proxies.py --json          # machine readable

Output:
    data/proxy_report.json   -> full report (ip, latency, country, alive)
    data/proxies_alive.txt   -> sirf alive proxies (clean list)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlparse

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from muse import net  # noqa: E402  gateway-aware chaining
DEFAULT_FILE = ROOT / "data" / "proxies.txt"
REPORT = ROOT / "data" / "proxy_report.json"
ALIVE = ROOT / "data" / "proxies_alive.txt"

CHECK_URLS = [
    "https://api.ipify.org?format=json",
    "https://ipinfo.io/json",
]


def norm(raw: str) -> str:
    """'host:port' ya 'user:pass@host:port' -> http:// URL."""
    raw = raw.strip()
    if not raw or raw.startswith("#"):
        return ""
    if "://" not in raw:
        raw = "http://" + raw
    return raw


def label(purl: str) -> str:
    """Proxy ka chhota naam — username ka session id nikal lo."""
    p = urlparse(purl)
    user = (p.username or "").replace("res-", "")
    return user or f"{p.hostname}:{p.port}"


def check(purl: str, timeout: float) -> dict:
    res = {
        "proxy": purl,
        "label": label(purl),
        "alive": False,
        "ip": "",
        "country": "",
        "city": "",
        "org": "",
        "latency_ms": 0,
        "error": "",
    }
    for url in CHECK_URLS:
        t0 = time.perf_counter()
        try:
            # sandbox me direct TCP nahi hota -> gateway -> proxy -> target
            code, body = net.chain_get(purl, url, timeout=timeout)
            if code >= 400 or code == 0:
                raise RuntimeError(f"HTTP {code}")
            dt = int((time.perf_counter() - t0) * 1000)
            data = json.loads(body)
        except Exception as e:  # noqa: BLE001
            res["error"] = f"{type(e).__name__}: {str(e)[:120]}"
            continue

        res["alive"] = True
        res["latency_ms"] = dt
        res["ip"] = data.get("ip") or data.get("query") or ""
        if "country" in data:
            res["country"] = str(data.get("country") or "")
        if "country" in data and isinstance(data["country"], str):
            res["country"] = data["country"]
        res["city"] = data.get("city", "")
        res["org"] = data.get("org", "") or data.get("isp", "")
        # ipinfo: country = "US", ipify: {} -> country khaali
        if not res["country"] and "country" in data:
            res["country"] = data["country"]
        res["error"] = ""
        break
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-f", "--file", default=str(DEFAULT_FILE))
    ap.add_argument("--concurrency", type=int, default=10)
    ap.add_argument("--timeout", type=float, default=20)
    ap.add_argument("--json", action="store_true", help="raw json print karo")
    args = ap.parse_args()

    f = Path(args.file)
    if not f.exists():
        print(f"[!] file nahi mili: {f}", file=sys.stderr)
        return 2

    raw = [norm(l) for l in f.read_text().splitlines()]
    proxies = [p for p in raw if p]
    # dedupe, order preserve
    seen: set[str] = set()
    uniq = [p for p in proxies if not (p in seen or seen.add(p))]
    if not uniq:
        print("[!] koi proxy nahi mila", file=sys.stderr)
        return 2

    print(f"[*] {len(uniq)} proxies check ho rahe hain (concurrency={args.concurrency}) ...\n")

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=args.concurrency) as ex:
        futs = {ex.submit(check, p, args.timeout): p for p in uniq}
        for i, fut in enumerate(as_completed(futs), 1):
            r = fut.result()
            results.append(r)
            mark = "OK  " if r["alive"] else "DEAD"
            if r["alive"]:
                print(
                    f"[{i:>2}/{len(uniq)}] {mark} {r['ip']:<16} "
                    f"{r['latency_ms']:>5}ms  {r['country']}  {r['org'][:28]}"
                )
            else:
                print(f"[{i:>2}/{len(uniq)}] {mark} {r['label'][:42]:<42} {r['error'][:60]}")

    results.sort(key=lambda x: (not x["alive"], x["latency_ms"]))
    alive = [r for r in results if r["alive"]]

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(results, indent=2))
    ALIVE.write_text("\n".join(r["proxy"] for r in alive) + ("\n" if alive else ""))

    print("\n" + "=" * 62)
    print(f"  ALIVE : {len(alive)}/{len(results)}")
    if alive:
        lat = sorted(r["latency_ms"] for r in alive)
        print(f"  LATENCY: min {lat[0]}ms | median {lat[len(lat)//2]}ms | max {lat[-1]}ms")
        ips = {r["ip"] for r in alive}
        print(f"  UNIQUE IPs: {len(ips)}")
        print(f"  COUNTRIES : {', '.join(sorted({r['country'] for r in alive if r['country']})) or '-'}")
    print("=" * 62)
    print(f"  report -> {REPORT.relative_to(ROOT)}")
    print(f"  clean  -> {ALIVE.relative_to(ROOT)}")

    if args.json:
        print(json.dumps(results, indent=2))
    return 0 if alive else 1


if __name__ == "__main__":
    raise SystemExit(main())
