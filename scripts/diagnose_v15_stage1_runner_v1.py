#!/usr/bin/env python3
from __future__ import annotations
import argparse, json
import numpy as np, pandas as pd, random
from run_universal_factor_zoo_v15_stage1_v1 import V15Env

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--root",required=True); ap.add_argument("--parent",required=True); ap.add_argument("--impl",required=True); ap.add_argument("--audit",required=True); ap.add_argument("--out",required=True)
    a=ap.parse_args(); env=V15Env(a.parent,a.impl,a.root,a.audit)
    rng=random.Random(150001); rows={}
    for part in ("train","selection","validation"):
        rows[part]=int(env.part[part].sum())
    samples=[]
    for i in range(20):
        g=env.random_g(rng)
        samples.append({"train":env.fast(g,"train"),"selection":env.portfolio(g,"selection"),"valid":env.portfolio(g,"validation")})
    out={"n":env.n,"columns":len(env.cols),"templates":len(env.unary)+len(env.thresh)+len(env.pair),
         "valid_rows":int(env.valid.sum()),"full_path_rows":int(env.full.sum()),
         "atr_finite_rows":int(np.isfinite(env.atr).sum()),
         "part_rows":rows,"t_min":int(env.t.min()),"t_max":int(env.t.max()),"t_iso":[str(pd.to_datetime(env.t.min(),unit="ms",utc=True)),str(pd.to_datetime(env.t.max(),unit="ms",utc=True))],
         "path_finite_rows":{k:int(np.isfinite(v).sum()) for k,v in env.path.items()},
         "funding_finite_rows":{k:int(np.isfinite(v).sum()) for k,v in env.funding.items()},
         "sample_metrics":samples}
    Path(a.out).write_text(json.dumps(out,indent=2,sort_keys=True))
    print(json.dumps(out,indent=2,sort_keys=True))
if __name__=="__main__":
    from pathlib import Path
    main()
