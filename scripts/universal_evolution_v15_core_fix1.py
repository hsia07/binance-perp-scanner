#!/usr/bin/env python3
"""v15 repair snapshot of the legacy core; do not edit historical v14 code.

Every charged evolution slot re-scores train metrics, including retained elites.
This budget is score-call parity, not unique DNA count or wall-clock equality.
Risk metrics are supplied by the development-only adapter.
"""
from __future__ import annotations

import copy, hashlib, json, math, random, heapq
from collections import OrderedDict
from dataclasses import dataclass, asdict
from pathlib import Path
import numpy as np
import pandas as pd

STEP_MS=15*60*1000
SIX_H_MS=6*60*60*1000

def ms(s): return int(pd.Timestamp(s).timestamp()*1000)
def sig(g):
    x=copy.deepcopy(g); x['clauses']=sorted(x['clauses'],key=lambda z:json.dumps(z,sort_keys=True))
    return json.dumps(x,sort_keys=True,separators=(',',':'))
def noise_n(g): return sum(c['kind']=='noise' for c in g['clauses'])
def pf(xs):
    if len(xs)==0:return 0.0
    w=float(xs[xs>0].sum()); l=-float(xs[xs<0].sum())
    return 999.0 if l<=1e-12 and w>0 else (0.0 if l<=1e-12 else min(999.0,w/l))
def maxdd(xs):
    if len(xs)==0:return 0.0
    eq=np.r_[0.0,np.cumsum(xs,dtype=np.float64)]
    return float(np.max(np.maximum.accumulate(eq)-eq))
def fq(v,m,q):
    x=v[m]; x=x[np.isfinite(x)]
    return float(np.quantile(x,q)) if len(x) else math.nan
def gate(m,g,noise=False):
    ok=(m['n']>=int(g['minimum_trades']) and m['effective_anchor_count']>=int(g['minimum_effective_anchors']) and m['expectancy_r']>=float(g['minimum_expectancy_r']) and m['profit_factor']>=float(g['minimum_profit_factor']) and m['max_drawdown_r']<=float(g['maximum_drawdown_r']) and m['positive_month_fraction']>=float(g['minimum_positive_month_fraction']))
    if 'maximum_symbol_trade_share' in g: ok=ok and m['max_symbol_trade_share']<=float(g['maximum_symbol_trade_share'])
    if noise and 'noise_gene_count_must_equal' in g: ok=ok and m['noise_gene_count']==int(g['noise_gene_count_must_equal'])
    return bool(ok)

@dataclass
class World:
    world_type:str; run_idx:int; seed:int; null_family:str|None; evaluation_budget:int
    selection_pass_count:int; validation_pass_count:int; best_validation_score:float|None
    best_validation:dict|None; top:list
    actual_train_metric_calls:int; unique_train_genomes:int

class Env:
    def __init__(self,spec_path):
        self.spec=json.loads(Path(spec_path).read_text())
        self._load(); self._templates(); self._groups()
        self.num={}; self.scalars={}; self.masks=OrderedDict(); self.outcomes=OrderedDict()

    def _load(self):
        reg=pd.read_csv('genes/gene_registry.csv')
        enabled=reg['enabled'].astype(str).str.lower().isin(['true','1'])
        self.cols=reg.loc[enabled,'source_column'].astype(str).tolist()
        assert len(self.cols)==54
        f=pd.read_csv('factor/oi_positioning_factor_panel.csv.gz',usecols=['anchor_t','symbol']+self.cols)
        ps=sorted(Path('path').glob('path_shard_*.csv.gz')); assert len(ps)==4
        p=pd.concat([pd.read_csv(x) for x in ps],ignore_index=True)
        assert len(f)==len(p)==int(self.spec['locked_inputs']['rows_expected'])
        d=f.merge(p,on=['anchor_t','symbol'],validate='one_to_one',sort=False)
        d.sort_values(['anchor_t','symbol'],kind='mergesort',inplace=True); d.reset_index(drop=True,inplace=True)
        self.d=d; self.n=len(d); self.t=d.anchor_t.to_numpy(np.int64); self.syms=d.symbol.astype(str).to_numpy()
        names=sorted(set(self.syms)); sm={s:i for i,s in enumerate(names)}; self.symnames=names
        self.sym=np.fromiter((sm[s] for s in self.syms),dtype=np.int32,count=self.n)
        self.raw={c:pd.to_numeric(d[c],errors='coerce').to_numpy(np.float32) for c in self.cols}
        tp=self.spec['time_partitions_utc']; self.part={}
        for k,key in [('train','evolution_train'),('selection','frozen_selection'),('validation','frozen_validation')]:
            a,b=map(ms,tp[key]); self.part[k]=(self.t>=a)&(self.t<b)
        assert not np.any(self.t>=ms(tp['final_holdout_start']))
        self.full=pd.to_numeric(d.full_48h_path_available,errors='coerce').fillna(0).to_numpy(np.int8)==1
        self.atr=self.raw['atr14_1h_pct']; self.valid=self.full&np.isfinite(self.atr)&(self.atr>0)
        self.liq=self.raw['median_daily_quotevol_7d']
        tm=pd.to_datetime(self.t,unit='ms',utc=True); self.month=(tm.year.to_numpy(np.int32)*12+tm.month.to_numpy(np.int32))
        self.acode,_=pd.factorize(self.t,sort=True); self.acode=self.acode.astype(np.int32)
        self.order=np.lexsort((self.sym,-np.nan_to_num(self.liq.astype(np.float64),nan=-np.inf),self.t)).astype(np.int64)
        self.porder={k:self.order[v[self.order]] for k,v in self.part.items()}
        self.path={}
        for h in self.spec['genome']['maximum_hold_hours']: self.path[f'ret_{h}h']=pd.to_numeric(d[f'ret_{h}h'],errors='coerce').to_numpy(np.float32)
        for m in self.spec['genome']['stop_atr_multiples']:
            tag=str(float(m)).replace('.','p')
            for s in ('up','down'):
                c=f'{s}_{tag}atr_first_bar'; self.path[c]=pd.to_numeric(d[c],errors='coerce').to_numpy(np.float32)

    def _templates(self):
        ops=self.spec['template_semantics']['unary_numeric']; qs=self.spec['template_semantics']['threshold_templates']['quantiles']
        self.unary=[f'U|{c}|{o}' for c in self.cols for o in ops]
        self.thresh=[f'T|{c}|{q:g}' for c in self.cols for q in qs]
        self.pairs=[(a,b) for i,a in enumerate(self.cols) for b in self.cols[i+1:]]
        self.pair=[f'P|{a}|{b}|{o}' for o in ('rank_difference','predicate_and','predicate_or') for a,b in self.pairs]
        assert (len(self.unary),len(self.thresh),len(self.pair),len(self.unary)+len(self.thresh)+len(self.pair))==(540,378,4293,5211)

    def _groups(self):
        o=np.argsort(self.sym,kind='stable'); x=self.sym[o]; cuts=np.flatnonzero(np.r_[True,x[1:]!=x[:-1],True]); self.sgroups=[o[cuts[i]:cuts[i+1]] for i in range(len(cuts)-1)]
        x=self.acode; cuts=np.flatnonzero(np.r_[True,x[1:]!=x[:-1],True]); self.aslices=[(cuts[i],cuts[i+1]) for i in range(len(cuts)-1)]

    def _rz(self,x,w):
        out=np.full(self.n,np.nan,np.float32); minp=max(2,w//2)
        for idx in self.sgroups:
            v=x[idx].astype(np.float64); ok=np.isfinite(v); z=np.where(ok,v,0.0)
            cs=np.r_[0.,np.cumsum(z)]; cq=np.r_[0.,np.cumsum(z*z)]; cc=np.r_[0,np.cumsum(ok.astype(np.int32))]
            e=np.arange(1,len(v)+1); s=np.maximum(0,e-w); n=cc[e]-cc[s]; sm=cs[e]-cs[s]; sq=cq[e]-cq[s]
            mean=np.divide(sm,n,out=np.full_like(sm,np.nan),where=n>0); var=np.maximum(np.divide(sq,n,out=np.full_like(sq,np.nan),where=n>0)-mean*mean,0)
            zz=np.divide(v-mean,np.sqrt(var),out=np.full_like(v,np.nan),where=(n>=minp)&(var>1e-18)&ok); out[idx]=zz.astype(np.float32)
        return out

    def _rank(self,x):
        out=np.full(self.n,np.nan,np.float32)
        for s,e in self.aslices:
            v=x[s:e]; pos=np.flatnonzero(np.isfinite(v))
            if not len(pos): continue
            vv=v[pos]; order=np.argsort(vv,kind='mergesort'); sv=vv[order]; ranks=np.empty(len(pos),np.float64)
            starts=np.r_[0,np.flatnonzero(sv[1:]!=sv[:-1])+1]; ends=np.r_[starts[1:],len(pos)]
            for a,b in zip(starts,ends): ranks[order[a:b]]=(((a+1)+b)/2.0)/len(pos)
            out[s+pos]=ranks.astype(np.float32)
        return out

    def vec(self,tid):
        if tid in self.num:return self.num[tid]
        p=tid.split('|')
        if p[0]=='N':
            nid=int(p[1]); a=(self.t//SIX_H_MS).astype(np.uint64); s=self.sym.astype(np.uint64)
            x=a*np.uint64(0x9E3779B185EBCA87)+s*np.uint64(0xC2B2AE3D27D4EB4F)+np.uint64(nid+1)*np.uint64(0x165667B19E3779F9)
            x^=x>>np.uint64(30); x*=np.uint64(0xBF58476D1CE4E5B9); x^=x>>np.uint64(27); x*=np.uint64(0x94D049BB133111EB); x^=x>>np.uint64(31)
            out=((x&np.uint64((1<<53)-1)).astype(np.float64)/float(1<<53)).astype(np.float32)
        else:
            _,c,o=p; x=self.raw[c]
            if o=='identity':out=x
            elif o=='negate':out=-x
            elif o=='signed_log1p':out=(np.sign(x)*np.log1p(np.abs(x))).astype(np.float32)
            elif o=='abs':out=np.abs(x)
            elif o=='clip_train_q01_q99':out=np.clip(x,fq(x,self.part['train'],.01),fq(x,self.part['train'],.99)).astype(np.float32)
            elif o in ('delta_1_anchor','delta_4_anchor'):
                lag=1 if o=='delta_1_anchor' else 4; out=np.full(self.n,np.nan,np.float32)
                for idx in self.sgroups:
                    if len(idx)>lag: out[idx[lag:]]=x[idx[lag:]]-x[idx[:-lag]]
            elif o in ('rolling_z_28_anchors','rolling_z_112_anchors'):out=self._rz(x,28 if o=='rolling_z_28_anchors' else 112)
            elif o=='rank_same_anchor':out=self._rank(x)
            else:raise KeyError(o)
        self.num[tid]=out; return out

    def _thr(self,key,q,v):
        k=(key,float(q))
        if k not in self.scalars:self.scalars[k]=fq(v,self.part['train'],float(q))
        return self.scalars[k]
    def _med(self,c):
        k=('med',c)
        if k not in self.scalars:self.scalars[k]=fq(self.raw[c],self.part['train'],.5)
        return self.scalars[k]

    def cmask(self,c):
        sk=json.dumps(c,sort_keys=True,separators=(',',':'))
        if sk in self.masks:
            x=self.masks.pop(sk); self.masks[sk]=x; return x
        k=c['kind']; orient=c.get('orientation','high')
        if k=='unary':
            v=self.vec(c['template']); th=self._thr(c['template'],c['q'],v); x=np.isfinite(v)&((v>=th) if orient=='high' else (v<=th))
        elif k=='threshold':
            _,col,q=c['template'].split('|'); v=self.raw[col]; th=self._thr(c['template'],float(q),v); x=np.isfinite(v)&((v>=th) if orient=='high' else (v<=th))
        elif k=='noise':
            v=self.vec(c['template']); th=self._thr(c['template'],c['q'],v); x=(v>=th) if orient=='high' else (v<=th)
        else:
            _,a,b,o=c['template'].split('|')
            if o=='rank_difference':
                d=self.vec(f'U|{a}|rank_same_anchor')-self.vec(f'U|{b}|rank_same_anchor'); th=self._thr(c['template'],c['q'],d); x=np.isfinite(d)&((d>=th) if orient=='high' else (d<=th))
            else:
                da,db=c['leg_directions']; xa,xb=self.raw[a],self.raw[b]; ma,mb=self._med(a),self._med(b)
                pa=np.isfinite(xa)&((xa>=ma) if da=='high' else (xa<=ma)); pb=np.isfinite(xb)&((xb>=mb) if db=='high' else (xb<=mb)); x=(pa&pb) if o=='predicate_and' else (pa|pb)
        x=np.asarray(x,bool); self.masks[sk]=x
        while len(self.masks)>512:self.masks.popitem(last=False)
        return x

    def gmask(self,g):
        x=self.valid.copy()
        for c in g['clauses']:
            x&=self.cmask(c)
            if not x.any():break
        return x

    def outcome(self,g,cost=None):
        cost=float(self.spec['outcome_decoder']['fitness_cost_scenario'] if cost is None else cost)
        key=(g['side'],float(g['stop_atr']),float(g['tp_atr']),int(g['hold_h']),cost)
        if key in self.outcomes:
            z=self.outcomes.pop(key); self.outcomes[key]=z; return z
        side,sl,tp,h=g['side'],float(g['stop_atr']),float(g['tp_atr']),int(g['hold_h']); hb=h*4
        st=str(sl).replace('.','p'); tt=str(tp).replace('.','p')
        if side=='long': sb=self.path[f'down_{st}atr_first_bar']; tb=self.path[f'up_{tt}atr_first_bar']; sign=1.
        else: sb=self.path[f'up_{st}atr_first_bar']; tb=self.path[f'down_{tt}atr_first_bar']; sign=-1.
        sh=np.isfinite(sb)&(sb<=hb); th=np.isfinite(tb)&(tb<=hb); adverse=sh&(~th|(sb<=tb)); profit=th&(~sh|(tb<sb))
        den=sl*self.atr.astype(np.float64); ret=self.path[f'ret_{h}h'].astype(np.float64); r=sign*ret/den-cost/den
        r[adverse]=-1.-cost/den[adverse]; r[profit]=tp/sl-cost/den[profit]
        ok=self.valid&np.isfinite(r)&np.isfinite(den)&(den>0); r[~ok]=np.nan
        dur=np.full(self.n,hb,np.int16); dur[adverse]=sb[adverse].astype(np.int16); dur[profit]=tb[profit].astype(np.int16); dur[~ok]=0
        z=(r.astype(np.float32),dur); self.outcomes[key]=z
        while len(self.outcomes)>64:self.outcomes.popitem(last=False)
        return z

    def firstk(self,mask,part,k):
        o=self.porder[part]; c=o[mask[o]]
        if not len(c):return c
        a=self.acode[c]; boundary=np.r_[True,a[1:]!=a[:-1]]; starts=np.zeros(len(c),np.int64); starts[boundary]=np.flatnonzero(boundary); starts=np.maximum.accumulate(starts); pos=np.arange(len(c))-starts
        return c[pos<k]

    def nullmap(self,fam,seed):
        rng=np.random.default_rng(seed); mp=np.arange(self.n,dtype=np.int64)
        for pm in self.part.values():
            good=pm&self.valid
            if fam=='symbolwise_circular_outcome_shift':
                for idx in self.sgroups:
                    q=idx[good[idx]]
                    if len(q)>1:mp[q]=np.roll(q,int(rng.integers(1,len(q))))
            elif fam=='within_month_outcome_permutation':
                for mon in np.unique(self.month[good]):
                    q=np.flatnonzero(good&(self.month==mon))
                    if len(q)>1:mp[q]=rng.permutation(q)
            else:raise KeyError(fam)
        return mp

    def metrics(self,rows,g,mp=None,part=None):
        r,_=self.outcome(g); src=rows if mp is None else mp[rows]; vals=r[src].astype(np.float64); ok=np.isfinite(vals); rows=rows[ok]; vals=vals[ok]; n=len(vals)
        complexity=sum(2 if c['kind']=='pair' else 1 for c in g['clauses'])
        if not n:return {'n':0,'effective_anchor_count':0,'expectancy_r':-999.,'lcb_expectancy_r':-999.,'worst_cost_expectancy_r':-999.,'profit_factor':0.,'max_drawdown_r':999.,'positive_month_fraction':0.,'max_symbol_trade_share':1.,'complexity':complexity,'score':-999.,'noise_gene_count':noise_n(g)}
        ac=self.acode[rows]; _,st=np.unique(ac,return_index=True); sums=np.add.reduceat(vals,st); cnt=np.diff(np.r_[st,n]); cl=sums/cnt; ne=len(cl); prior=int(self.spec['fixed_tiebreak_score']['prior_effective_anchors']); shr=float(cl.sum()/(ne+prior)); sd=float(cl.std(ddof=1)) if ne>=2 else max(abs(float(cl[0])),1.); lcb=shr-float(self.spec['fixed_tiebreak_score']['lcb_z'])*sd/math.sqrt(max(1,ne))
        exp=float(vals.mean()); P=pf(vals); dd,pos=self.calendar_risk(rows,vals,g,mp,part); _,sc=np.unique(self.sym[rows],return_counts=True); share=float(sc.max()/n)
        w=self.spec['fixed_tiebreak_score']; score=float(w['lcb_expectancy_weight'])*lcb+float(w['expectancy_weight'])*exp+float(w['log_pf_weight'])*math.log(max(1e-6,min(999.,P)))+float(w['positive_month_fraction_weight'])*(2*pos-1)-float(w['drawdown_penalty_per_r'])*dd-float(w['complexity_penalty_per_clause'])*complexity-float(w['symbol_concentration_penalty'])*share
        h=hashlib.sha1(); h.update(rows.astype(np.int64).tobytes()); h.update(f"{g['side']}|{g['stop_atr']}|{g['tp_atr']}|{g['hold_h']}".encode())
        return {'n':n,'effective_anchor_count':ne,'expectancy_r':exp,'lcb_expectancy_r':float(lcb),'worst_cost_expectancy_r':exp,'profit_factor':float(P),'max_drawdown_r':dd,'positive_month_fraction':pos,'max_symbol_trade_share':share,'complexity':complexity,'score':score,'noise_gene_count':noise_n(g),'phenotype_hash':h.hexdigest()}

    def fast(self,g,part='train',mp=None):
        m=self.gmask(g)&self.part[part]; rows=self.firstk(m,part,int(self.spec['search_execution']['maximum_new_entries_per_anchor'])); return self.metrics(rows,g,mp,part)

    def portfolio(self,g,part,mp=None):
        m=self.gmask(g)&self.part[part]; o=self.porder[part]; cand=o[m[o]]
        if not len(cand):return self.metrics(cand,g,mp,part)
        r,dur=self.outcome(g); maxp=int(self.spec['search_execution']['maximum_concurrent_positions_for_frozen_validation']); maxn=int(self.spec['search_execution']['maximum_new_entries_per_anchor']); chosen=[]; heap=[]; active=set(); i=0
        while i<len(cand):
            t=int(self.t[cand[i]])
            while heap and heap[0][0]<=t:
                _,sy=heapq.heappop(heap); active.discard(sy)
            j=i+1
            while j<len(cand) and self.t[cand[j]]==t:j+=1
            want=min(maxn,max(0,maxp-len(heap))); added=0
            for row in cand[i:j]:
                if added>=want:break
                sy=int(self.sym[row]); src=int(row if mp is None else mp[row])
                if sy in active or not np.isfinite(r[src]) or int(dur[src])<=0:continue
                chosen.append(int(row)); heapq.heappush(heap,(t+int(dur[src])*STEP_MS,sy)); active.add(sy); added+=1
            i=j
        return self.metrics(np.asarray(chosen,np.int64),g,mp,part)

    def clause(self,rng):
        gs=self.spec['genome']; qs=gs['clause_numeric_threshold_quantiles']; ds=gs['clause_orientation']; npb=float(self.spec['template_semantics']['synthetic_noise_controls']['clause_sampling_probability'])
        if rng.random()<npb:return {'kind':'noise','template':f"N|{rng.randrange(int(self.spec['template_semantics']['synthetic_noise_controls']['count']))}",'q':rng.choice(qs),'orientation':rng.choice(ds)}
        fam=rng.randrange(3)
        if fam==0:return {'kind':'unary','template':rng.choice(self.unary),'q':rng.choice(qs),'orientation':rng.choice(ds)}
        if fam==1:return {'kind':'threshold','template':rng.choice(self.thresh),'orientation':rng.choice(ds)}
        op=rng.choice(('rank_difference','predicate_and','predicate_or')); a,b=rng.choice(self.pairs); t=f'P|{a}|{b}|{op}'
        return ({'kind':'pair','template':t,'q':rng.choice(qs),'orientation':rng.choice(ds)} if op=='rank_difference' else {'kind':'pair','template':t,'leg_directions':[rng.choice(ds),rng.choice(ds)]})

    def random_g(self,rng):
        gs=self.spec['genome']; n=rng.randint(int(gs['minimum_clauses']),int(gs['maximum_clauses'])); cs=[]; used=set()
        while len(cs)<n:
            c=self.clause(rng)
            if c['template'] not in used:used.add(c['template']); cs.append(c)
        return {'side':rng.choice(gs['side']),'clauses':cs,'stop_atr':float(rng.choice(gs['stop_atr_multiples'])),'tp_atr':float(rng.choice(gs['take_profit_atr_multiples'])),'hold_h':int(rng.choice(gs['maximum_hold_hours']))}

    def mutate(self,p,rng):
        g=copy.deepcopy(p); gs=self.spec['genome']; n=rng.randint(int(self.spec['evolution']['mutation_edits_min']),int(self.spec['evolution']['mutation_edits_max']))
        for _ in range(n):
            ops=['replace','side','stop','tp','hold','modify']
            if len(g['clauses'])<int(gs['maximum_clauses']):ops.append('add')
            if len(g['clauses'])>int(gs['minimum_clauses']):ops.append('remove')
            op=rng.choice(ops)
            if op in ('replace','add'):
                used={c['template'] for c in g['clauses']}; c=None
                for _z in range(30):
                    q=self.clause(rng)
                    if q['template'] not in used:c=q;break
                if c:
                    if op=='replace':g['clauses'][rng.randrange(len(g['clauses']))]=c
                    else:g['clauses'].append(c)
            elif op=='remove':g['clauses'].pop(rng.randrange(len(g['clauses'])))
            elif op=='side':g['side']='short' if g['side']=='long' else 'long'
            elif op=='stop':g['stop_atr']=float(rng.choice(gs['stop_atr_multiples']))
            elif op=='tp':g['tp_atr']=float(rng.choice(gs['take_profit_atr_multiples']))
            elif op=='hold':g['hold_h']=int(rng.choice(gs['maximum_hold_hours']))
            else:
                c=g['clauses'][rng.randrange(len(g['clauses']))]
                if 'orientation' in c and rng.random()<.5:c['orientation']='low' if c['orientation']=='high' else 'high'
                elif 'q' in c:c['q']=rng.choice(gs['clause_numeric_threshold_quantiles'])
                elif 'leg_directions' in c:
                    z=rng.randrange(2); c['leg_directions'][z]='low' if c['leg_directions'][z]=='high' else 'high'
        return g

    def cross(self,a,b,rng):
        gs=self.spec['genome']; pool={c['template']:c for c in a['clauses']+b['clauses']}; vals=list(pool.values()); rng.shuffle(vals); target=rng.randint(int(gs['minimum_clauses']),int(gs['maximum_clauses']))
        while len(vals)<target:
            c=self.clause(rng)
            if c['template'] not in {x['template'] for x in vals}:vals.append(c)
        return {'side':rng.choice([a['side'],b['side']]),'clauses':copy.deepcopy(vals[:target]),'stop_atr':float(rng.choice([a['stop_atr'],b['stop_atr']])),'tp_atr':float(rng.choice([a['tp_atr'],b['tp_atr']])),'hold_h':int(rng.choice([a['hold_h'],b['hold_h']]))}

    def prank(self,items):
        V=[np.array([m['lcb_expectancy_r'],m['effective_anchor_count'],m['positive_month_fraction'],m['worst_cost_expectancy_r'],-m['max_drawdown_r'],-m['complexity'],-m['max_symbol_trade_share']],float) for _,m in items]; n=len(V); dc=[0]*n; dl=[[] for _ in range(n)]
        for i in range(n):
            for j in range(i+1,n):
                a=np.all(V[i]>=V[j]) and np.any(V[i]>V[j]); b=np.all(V[j]>=V[i]) and np.any(V[j]>V[i])
                if a:dl[i].append(j);dc[j]+=1
                elif b:dl[j].append(i);dc[i]+=1
        F=[[i for i,x in enumerate(dc) if x==0]]; rank=[999]*n; k=0
        while k<len(F) and F[k]:
            nxt=[]
            for i in F[k]:
                rank[i]=k
                for j in dl[i]:dc[j]-=1;nxt.append(j) if dc[j]==0 else None
            if nxt:F.append(nxt)
            k+=1
        return rank

    def finalize(self,hall,mp,typ,idx,seed,fam,budget):
        hof=sorted(hall.values(),key=lambda x:x[1]['score'],reverse=True)[:int(self.spec['evolution']['train_hall_of_fame_size'])]; sel=[]
        for g,tm in hof:
            sm=self.portfolio(g,'selection',mp)
            if gate(sm,self.spec['frozen_candidate_gates']['selection']):sel.append((g,tm,sm))
        sel.sort(key=lambda x:x[2]['score'],reverse=True); frozen=sel[:int(self.spec['evolution']['maximum_frozen_genomes_per_world'])]; top=[]
        for g,tm,sm in frozen:
            vm=self.portfolio(g,'validation',mp); top.append({'genome':g,'train':tm,'selection':sm,'validation':vm,'validation_gate_pass':gate(vm,self.spec['frozen_candidate_gates']['validation'],True)})
        top.sort(key=lambda x:x['validation']['score'],reverse=True); best=top[0] if top else None
        return World(typ,idx,seed,fam,budget,len(sel),sum(x['validation_gate_pass'] for x in top),best['validation']['score'] if best else None,best,top,budget,len(hall))

    def evolve(self,idx,seed,mp=None,typ='real',fam=None,smoke=False):
        rng=random.Random(seed); ev=self.spec['evolution']; islands=2 if smoke else int(ev['islands']); popn=6 if smoke else int(ev['population_per_island']); gens=2 if smoke else int(ev['generations']); elite=max(1,int(round(popn*float(ev['elite_fraction_per_island'])))); pops=[[self.random_g(rng) for _ in range(popn)] for _ in range(islands)]; cache={}; hall={}; budget=0
        for gen in range(gens):
            RB=[]
            for pop in pops:
                items=[]
                for g in pop:
                    s=sig(g)
                    cache[s]=self.fast(g,'train',mp)  # Every charged slot is an actual score call.
                    items.append((g,cache[s])); budget+=1
                    if s not in hall or cache[s]['score']>hall[s][1]['score']:hall[s]=(copy.deepcopy(g),dict(cache[s]))
                ranks=self.prank(items); r=[(g,m,z) for (g,m),z in zip(items,ranks)]; r.sort(key=lambda q:(q[2],-q[1]['score'])); RB.append(r)
            NP=[]
            for r in RB:
                E=[]; ph=set()
                for g,m,_ in r:
                    h=m.get('phenotype_hash')
                    if h in ph:continue
                    ph.add(h);E.append(copy.deepcopy(g))
                    if len(E)>=elite:break
                if not E:E=[self.random_g(rng)]
                C=E[:]; seen={sig(x) for x in C}; tries=0
                while len(C)<popn and tries<popn*100:
                    tries+=1; c=self.cross(*rng.sample(E,2),rng) if rng.random()<float(ev['crossover_probability']) and len(E)>=2 else copy.deepcopy(rng.choice(E)); c=self.mutate(c,rng); s=sig(c)
                    if s not in seen:seen.add(s);C.append(c)
                while len(C)<popn:
                    c=self.random_g(rng); s=sig(c)
                    if s not in seen:seen.add(s);C.append(c)
                NP.append(C)
            if (gen+1)%int(ev['migration_every_generations'])==0 and islands>1:
                B=[copy.deepcopy(r[0][0]) for r in RB]
                for i in range(islands):NP[(i+1)%islands][-1]=B[i]
            pops=NP
        expected=islands*popn*gens
        assert budget==expected
        return self.finalize(hall,mp,typ,idx,seed,fam,budget)

    def random_world(self,idx,seed):
        rng=random.Random(seed); budget=int(self.spec['evolution']['evaluations_per_world']); hall={}
        for _ in range(budget):
            g=self.random_g(rng); m=self.fast(g); s=sig(g)
            if s not in hall or m['score']>hall[s][1]['score']:hall[s]=(copy.deepcopy(g),dict(m))
        return self.finalize(hall,None,'random',idx,seed,None,budget)

def wd(w): return asdict(w)
