#!/usr/bin/env python3
"""Transport-only retry wrapper for pump_habitat_barlevel_v1.

This file changes no preregistered strategy, causality, friction, or simulation
rule. It only retries transient Binance Vision HTTP 5xx/network failures.
"""
from __future__ import annotations

import csv
import io
import time
import urllib.error
import urllib.request
import zipfile

import build_pump_habitat_barlevel_v1 as base


def robust_fetch_zip_rows(symbol, key, retries=7):
    url = base.archive_url(symbol, key)
    err = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": base.UA})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return key, [], {"url": url, "status": 404}
            err = e
            if e.code < 500 and e.code not in (408, 429):
                raise
        except (urllib.error.URLError, TimeoutError) as e:
            err = e
        if attempt == retries - 1:
            raise err
        time.sleep(min(12.0, 0.75 * (2 ** attempt)))
    else:
        raise RuntimeError(f"unreachable retry loop: {url}")

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        members = zf.namelist()
        if len(members) != 1:
            raise RuntimeError(f"unexpected zip members {url}: {members}")
        text = zf.read(members[0]).decode("utf-8")
    rr = list(csv.reader(io.StringIO(text)))
    if rr and rr[0] and not rr[0][0].replace(".", "", 1).isdigit():
        rr = rr[1:]
    bars = []
    for x in rr:
        if len(x) < 8:
            continue
        try:
            t = int(float(x[0]))
            if t >= base.FINAL_MS:
                continue
            bars.append(base.Bar(t, x[1], x[2], x[3], x[4], x[7]))
        except (ValueError, TypeError):
            continue
    return key, bars, {"url": url, "status": 200, "zip_bytes": len(raw), "rows": len(bars)}


if __name__ == "__main__":
    base.fetch_zip_rows = robust_fetch_zip_rows
    base.main()
