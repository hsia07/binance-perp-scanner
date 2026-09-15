#!/usr/bin/env python3
from __future__ import annotations
import argparse, copy, json, sys
from collections import OrderedDict
from pathlib import Path
import numpy as np
import pandas as pd

sys.path.insert(0, "scripts")
import universal_evolution_v14_core as base

def ms(x):
    return int(pd.Timestamp(x).timestamp() * 1000)

def tag(x):
    return str(float(x)).replace(".", "p")

class V15Env(base.Env):
    def __init__(self, parent_path, impl_path, root, audit_path):
        parent=json.loads(Path(parent_path).read_text())
        impl=json.loads(Path(impl_path).read_text())
        audit=json.loads(Path(audit_path).read_text())
        assert parent["status"]=="PREREGISTERED_BEFORE_SEARCH"
        assert impl["status"]=="PREREGISTERED_BEFORE_SEARCH"
        assert audit["status"]=="PASS" and audit["final_holdout_read"] is False
        self.root=Path(root)
        self.spec=copy.deepcopy(parent)
        self.spec.setdefault("locked_inputs", {})["rows_expected"]=int(audit["rows"])
        w=parent["windows"]["development"]
        self.spec["time_partitions_utc"]={
            "evolution_train":[w["train"]["start"],w["train"]["end"]],
            "frozen_selection":[w["selection"]["start"],w["selection"]["end"]],
            "frozen_validation":[w["validation"]["start"],w["validation"]["end"]],
            "final_holdout_start":parent["windows"]["final_holdout"]["start"]
        }
        g=impl["genome"]
        self.spec["genome"]={
            "side":g["side"], "minimum_clauses":min(g["clauses"]), "maximum_clauses":max(g["clauses"]),
            "clause_numeric_threshold_quantiles":g["threshold_quantiles"],
            "clause_orientation":g["orientations"],
            "stop_atr_multiples":g["stop_atr_multiples"],
            "take_profit_atr_multiples":g["take_profit_atr_multiples"],
            "maximum_hold_hours":g["maximum_hold_hours"]
        }
        self.spec["template_semantics"]={
            "unary_numeric":impl["transforms"],
            "threshold_templates":{"quantiles":g["threshold_quantiles"]},
            "synthetic_noise_controls":{"count":g["synthetic_noise_count"],"clause_sampling_probability":g["noise_clause_probability"]}
        }
        self.spec["outcome_decoder"]={"fitness_cost_scenario":parent["cost_and_outcome"]["round_trip_cost"][0],"funding_cashflow_in_outcome":True}
        self.spec["search_execution"]={
            "maximum_new_entries_per_anchor":impl["portfolio"]["maximum_new_entries_per_anchor"],
            "maximum_concurrent_positions_for_frozen_validation":impl["portfolio"]["maximum_concurrent_positions"],
            "one_position_per_symbol":impl["portfolio"]["one_position_per_symbol"]
        }
        self.spec["evolution"]={
            "real_seed_count":impl["evolution"]["real_worlds"], "base_seed":150001,
            "islands":impl["evolution"]["islands"], "population_per_island":impl["evolution"]["population_per_island"],
            "generations":impl["evolution"]["generations"], "evaluations_per_world":impl["evolution"]["evaluations_per_world"],
            "elite_fraction_per_island":impl["evolution"]["elite_fraction"],
            "migration_every_generations":impl["evolution"]["migration_every_generations"],
            "mutation_edits_min":min(impl["evolution"]["mutation_edits"]), "mutation_edits_max":max(impl["evolution"]["mutation_edits"]),
            "crossover_probability":impl["evolution"]["crossover_probability"], "clone_cap":impl["evolution"]["clone_cap"],
            "train_hall_of_fame_size":20, "maximum_frozen_genomes_per_world":5
        }
        self.spec["fixed_tiebreak_score"]={"lcb_expectancy_weight":2.0,"expectancy_weight":0.5,"log_pf_weight":0.1,
            "positive_month_fraction_weight":0.25,"drawdown_penalty_per_r":0.02,
            "complexity_penalty_per_clause":0.03,"symbol_concentration_penalty":0.25,
            "lcb_z":1.0,"prior_effective_anchors":30}
        def gate_map(x, validation=False):
            z={"minimum_trades":x["n_min"],"minimum_effective_anchors":x["effective_anchors_min"],
               "minimum_expectancy_r":x["expectancy_r_min"],"minimum_profit_factor":x["profit_factor_min"],
               "maximum_drawdown_r":x["max_drawdown_r"],"minimum_positive_month_fraction":x["positive_month_fraction_min"]}
            if validation: z["maximum_symbol_trade_share"]=x["max_symbol_trade_share"]; z["noise_gene_count_must_equal"]=x["noise_gene_count"]
            return z
        self.spec["frozen_candidate_gates"]={"selection":gate_map(parent["gates"]["selection"]),
            "validation":gate_map(parent["gates"]["validation"],True)}
        self._load(); self._templates(); self._groups()
        self.num=OrderedDict(); self.scalars=OrderedDict(); self.masks=OrderedDict(); self.outcomes=OrderedDict()

    def _load(self):
        f=pd.read_csv(self.root/"causal_factor_panel.csv.gz",low_memory=False)
        p=pd.read_csv(self.root/"path_outcome_substrate.csv.gz",low_memory=False)
        c=pd.read_csv(self.root/"funding_cashflow_substrate.csv.gz",low_memory=False)
        for d in (f,p,c):
            raw=d["anchor_t"]; nums=pd.to_numeric(raw,errors="coerce")
            if nums.notna().all():
                unit="ms" if abs(float(nums.max()))>1e11 else "s"
                d["anchor_t"]=pd.to_datetime(nums,unit=unit,utc=True).astype("int64")//10**6
            else:
                d["anchor_t"]=pd.to_datetime(raw,utc=True).astype("int64")//10**6
            if int(pd.to_numeric(d["anchor_t"],errors="coerce").max()) < 100000000000:
                d["anchor_t"]=pd.to_numeric(d["anchor_t"],errors="raise").astype("int64")*1000
            assert int(d["anchor_t"].min()) > 1500000000000
            d["symbol"]=d["symbol"].astype(str)
        f=f.sort_values(["anchor_t","symbol"],kind="mergesort").reset_index(drop=True)
        p=p.set_index(["anchor_t","symbol"]).loc[pd.MultiIndex.from_frame(f[["anchor_t","symbol"]])].reset_index()
        c=c.set_index(["anchor_t","symbol"]).loc[pd.MultiIndex.from_frame(f[["anchor_t","symbol"]])].reset_index()
        self.d=f; self.n=len(f); self.t=f.anchor_t.to_numpy(np.int64); self.syms=f.symbol.to_numpy()
        names=sorted(set(self.syms)); sm={s:i for i,s in enumerate(names)}
        self.symnames=names; self.sym=np.fromiter((sm[s] for s in self.syms),dtype=np.int32,count=self.n)
        excluded={"anchor_t","symbol","input_time_min","input_time_max"}
        self.cols=[x for x in f.columns if x not in excluded and pd.api.types.is_numeric_dtype(f[x])]
        self.raw={x:pd.to_numeric(f[x],errors="coerce").to_numpy(np.float32) for x in self.cols}
        tp=self.spec["time_partitions_utc"]; self.part={}
        for k,key in [("train","evolution_train"),("selection","frozen_selection"),("validation","frozen_validation")]:
            a,b=map(ms,tp[key]); self.part[k]=(self.t>=a)&(self.t<b)
        assert not np.any(self.t>=ms(tp["final_holdout_start"]))
        self.full=pd.to_numeric(p["full_48h_path_available"],errors="coerce").fillna(0).to_numpy(np.int8)==1
        self.atr=self.raw["atr14_1h_pct"]; self.valid=self.full&np.isfinite(self.atr)&(self.atr>0)
        liq=self.raw.get("median_daily_quotevol_7d",np.ones(self.n,np.float32)); self.liq=liq
        tm=pd.to_datetime(self.t,unit="ms",utc=True); self.month=tm.year.to_numpy(np.int32)*12+tm.month.to_numpy(np.int32)
        self.acode,_=pd.factorize(self.t,sort=True); self.acode=self.acode.astype(np.int32)
        self.order=np.lexsort((self.sym,-np.nan_to_num(self.liq.astype(np.float64),nan=-np.inf),self.t)).astype(np.int64)
        self.porder={k:self.order[v[self.order]] for k,v in self.part.items()}
        self.path={}
        for h in self.spec["genome"]["maximum_hold_hours"]: self.path[f"ret_{h}h"]=pd.to_numeric(p[f"ret_{h}h"],errors="coerce").to_numpy(np.float32)
        for m in self.spec["genome"]["stop_atr_multiples"]:
            for s in ("up","down"): self.path[f"{s}_{tag(m)}atr_first_bar"]=pd.to_numeric(p[f"{s}_{tag(m)}atr_first_bar"],errors="coerce").to_numpy(np.float32)
        self.funding={x:pd.to_numeric(c[x],errors="coerce").to_numpy(np.float64) for x in c.columns if x.startswith("funding_rate_sum_")}

    def _templates(self):
        ops=self.spec["template_semantics"]["unary_numeric"]; qs=self.spec["template_semantics"]["threshold_templates"]["quantiles"]
        self.unary=[f"U|{c}|{o}" for c in self.cols for o in ops]
        self.thresh=[f"T|{c}|{q:g}" for c in self.cols for q in qs]
        pairs=[(a,b) for i,a in enumerate(self.cols) for b in self.cols[i+1:]]
        self.pairs=pairs
        self.pair=[f"P|{a}|{b}|{o}" for o in ("rank_difference","predicate_and","predicate_or") for a,b in pairs]

    def outcome(self,g,cost=None):
        cost=float(self.spec["outcome_decoder"]["fitness_cost_scenario"] if cost is None else cost)
        key=("v15",g["side"],float(g["stop_atr"]),float(g["tp_atr"]),int(g["hold_h"]),cost)
        if key in self.outcomes: return self.outcomes[key]
        side,sl,tp,h=g["side"],float(g["stop_atr"]),float(g["tp_atr"]),int(g["hold_h"])
        st,tt=tag(sl),tag(tp); hb=h*4
        if side=="long":
            sb,tb=self.path[f"down_{st}atr_first_bar"],self.path[f"up_{tt}atr_first_bar"]
            sf,tf=self.funding.get(f"funding_rate_sum_down_{st}atr_first_hit"),self.funding.get(f"funding_rate_sum_up_{tt}atr_first_hit")
            sign,fsign=1.0,-1.0
        else:
            sb,tb=self.path[f"up_{st}atr_first_bar"],self.path[f"down_{tt}atr_first_bar"]
            sf,tf=self.funding.get(f"funding_rate_sum_up_{st}atr_first_hit"),self.funding.get(f"funding_rate_sum_down_{tt}atr_first_hit")
            sign,fsign=-1.0,1.0
        hold=self.funding.get(f"funding_rate_sum_hold_{h}h")
        assert sf is not None and tf is not None and hold is not None
        sh=np.isfinite(sb)&(sb<=hb); th=np.isfinite(tb)&(tb<=hb)
        adverse=sh&(~th|(sb<=tb)); profit=th&(~sh|(tb<sb))
        den=sl*self.atr.astype(np.float64); ret=self.path[f"ret_{h}h"].astype(np.float64)
        r=sign*ret/den-cost/den
        r[adverse]=-1.-cost/den[adverse]; r[profit]=tp/sl-cost/den[profit]
        fund=hold.copy(); fund[adverse]=sf[adverse]; fund[profit]=tf[profit]
        r += fsign*fund/den
        ok=self.valid&np.isfinite(r)&np.isfinite(den)&(den>0)&np.isfinite(fund); r[~ok]=np.nan
        dur=np.full(self.n,hb,np.int16); dur[adverse]=sb[adverse].astype(np.int16); dur[profit]=tb[profit].astype(np.int16); dur[~ok]=0
        self.outcomes[key]=(r.astype(np.float32),dur); return self.outcomes[key]

def run(args):
    env=V15Env(args.parent,args.impl,args.root,args.audit)
    mode=args.mode
    base_seed=150001
    if mode=="smoke":
        worlds=[env.evolve(0,base_seed,None,"real",None,True)]
    elif mode=="real":
        start=args.group*4; stop=min(start+4,8)
        worlds=[env.evolve(i,base_seed+i,None,"real",None,False) for i in range(start,stop)]
    elif mode=="random":
        start=args.group*4; stop=min(start+4,8)
        worlds=[env.random_world(i,base_seed+50000+i) for i in range(start,stop)]
    elif mode=="null":
        start=args.group*10; stop=min(start+10,40); worlds=[]
        for i in range(start,stop):
            fam="symbolwise_circular_outcome_shift" if i<20 else "within_month_outcome_permutation"
            worlds.append(env.evolve(i,base_seed+100000+i,env.nullmap(fam,base_seed+900000+i),"null",fam,False))
    else:
        raise SystemExit(mode)
    out={"status":"PASS","mode":mode,"group":args.group,"search_started":True,
         "worlds":[base.wd(w) for w in worlds],"final_holdout_read":False,
         "funding_cashflow_in_outcome":True,"factor_columns":len(env.cols),
         "template_count":len(env.unary)+len(env.thresh)+len(env.pair)}
    Path(args.out).write_text(json.dumps(out,indent=2,sort_keys=True))

if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--mode",choices=["smoke","real","random","null"],required=True)
    ap.add_argument("--group",type=int,default=0)
    ap.add_argument("--root",required=True); ap.add_argument("--parent",required=True)
    ap.add_argument("--impl",required=True); ap.add_argument("--audit",required=True); ap.add_argument("--out",required=True)
    run(ap.parse_args())
