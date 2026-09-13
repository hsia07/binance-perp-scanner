#!/usr/bin/env python3
"""Inspect locked historical inputs before v16 substrate construction.

This is deliberately an inspection-only step: it never computes outcomes, reads
the new Final window, or fills missing columns.  It records the exact schemas,
coverage and gaps so the subsequent builder can fail closed.
"""
from __future__ import annotations
import argparse, gzip, hashlib, json, pathlib, re
import pandas as pd

FORBIDDEN = re.compile(r"(future|outcome|label|mfe|mae|realized_r|final_holdout)", re.I)

def sha256(path: pathlib.Path) -> str:
    h=hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda:f.read(1024*1024), b''): h.update(chunk)
    return h.hexdigest()

def inspect_csv(path: pathlib.Path) -> dict:
    frame = pd.read_csv(path, compression='gzip', nrows=5)
    cols = [str(c) for c in frame.columns]
    bad = [c for c in cols if FORBIDDEN.search(c)]
    full = pd.read_csv(path, compression='gzip', usecols=['anchor_t','symbol'])
    ts = pd.to_datetime(full['anchor_t'], unit='ms', utc=True, errors='coerce')
    return {
        'file': path.name, 'sha256': sha256(path), 'rows': int(len(full)),
        'columns': cols, 'column_count': len(cols), 'forbidden_columns': bad,
        'symbols': int(full['symbol'].nunique()),
        'start_utc': None if ts.dropna().empty else ts.min().isoformat(),
        'end_utc_inclusive': None if ts.dropna().empty else ts.max().isoformat(),
        'null_anchor_t': int(full['anchor_t'].isna().sum()),
        'null_symbol': int(full['symbol'].isna().sum()),
    }

def main() -> None:
    ap=argparse.ArgumentParser(); ap.add_argument('--input-root', required=True); ap.add_argument('--output', required=True)
    a=ap.parse_args(); root=pathlib.Path(a.input_root)
    files=sorted(root.rglob('*.csv.gz'))
    if not files: raise SystemExit('NO_INPUT_CSV_GZ')
    items=[inspect_csv(p) for p in files]
    if any(x['forbidden_columns'] for x in items): raise SystemExit('FORBIDDEN_INPUT_COLUMN')
    by_name={x['file']:x for x in items}
    anchors=[]
    for p in files:
        d=pd.read_csv(p,compression='gzip',usecols=['anchor_t'])
        anchors.extend(pd.to_numeric(d['anchor_t'],errors='coerce').dropna().astype('int64').tolist())
    anchors=sorted(set(anchors))
    result={
      'status':'PASS', 'inspection_only':True,
      'input_root':str(root), 'files':items,
      'union_anchor_count':len(anchors),
      'union_start_utc':None if not anchors else pd.to_datetime(anchors[0],unit='ms',utc=True).isoformat(),
      'union_end_utc_inclusive':None if not anchors else pd.to_datetime(anchors[-1],unit='ms',utc=True).isoformat(),
      'no_outcome_or_final_read':True,
    }
    pathlib.Path(a.output).write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
    print(json.dumps(result,indent=2,sort_keys=True))
if __name__=='__main__': main()

