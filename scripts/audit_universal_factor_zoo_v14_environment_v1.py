#!/usr/bin/env python3
from __future__ import annotations

import csv
import gzip
import json
import math
import re
from pathlib import Path

SPEC = Path('research_specs/universal_factor_zoo_v14_environment_audit_v1.json')
PATH_SPEC = Path('research_specs/universal_factor_zoo_v14_path_substrate_v1.json')
GENE_SPEC = Path('research_specs/universal_factor_zoo_v14_gene_registry_v1.json')
FACTOR = Path('factor/oi_positioning_factor_panel.csv.gz')
PATH_DIR = Path('path')
GENE_DIR = Path('genes')
OUT = Path('backtest_results/universal_factor_zoo_v14_environment_audit_v2')
FINAL_START = 1757721600000
EXPECTED_ROWS = 806043


def err(errors, code, detail):
    errors.append({'code': code, 'detail': detail})


def warn(warnings, code, detail):
    warnings.append({'code': code, 'detail': detail})


def finite(v):
    try:
        return math.isfinite(float(v))
    except Exception:
        return False


def read_factor(errors):
    keys=set(); rows=duplicate=bad_align=final_rows=0; min_t=max_t=None
    with gzip.open(FACTOR,'rt',encoding='utf-8',newline='') as f:
        rd=csv.DictReader(f); header=rd.fieldnames or []
        for r in rd:
            rows+=1; t=int(r['anchor_t']); s=r['symbol']; k=(t,s)
            if k in keys: duplicate+=1
            keys.add(k)
            if t%(6*3600*1000)!=0: bad_align+=1
            if t>=FINAL_START: final_rows+=1
            min_t=t if min_t is None else min(min_t,t)
            max_t=t if max_t is None else max(max_t,t)
    if rows!=EXPECTED_ROWS: err(errors,'FACTOR_ROW_COUNT',f'{rows} != {EXPECTED_ROWS}')
    if duplicate: err(errors,'FACTOR_DUPLICATE_KEYS',duplicate)
    if len(keys)!=rows: err(errors,'FACTOR_KEY_CARDINALITY',f'{len(keys)} != {rows}')
    if bad_align: err(errors,'FACTOR_ANCHOR_ALIGNMENT',bad_align)
    if final_rows: err(errors,'FACTOR_FINAL_CONTAMINATION',final_rows)
    return header,keys,{'rows':rows,'min_anchor_t':min_t,'max_anchor_t':max_t}


def expected_path_fields(path_spec):
    fields={'anchor_t','symbol','entry_open','path_bars_available','full_48h_path_available'}
    for h in path_spec['forward_horizons_hours']:
        fields|={f'ret_{h}h',f'mfe_{h}h',f'mae_{h}h'}
    for m in path_spec['barrier_atr_multiples']:
        tag=str(float(m)).replace('.','p')
        fields|={f'up_{tag}atr_first_bar',f'down_{tag}atr_first_bar',f'{tag}atr_same_bar_tie'}
    return fields


def read_paths(factor_keys,errors,warnings,path_spec):
    files=sorted(PATH_DIR.glob('path_shard_*.csv.gz'))
    if len(files)!=4: err(errors,'PATH_SHARD_COUNT',f'{len(files)} != 4')
    keys=set(); rows=duplicate=final_rows=incomplete=unsafe=bad_entry=bad_offsets=tie_mismatch=0
    expected=expected_path_fields(path_spec); extras=set(); missing=set()
    for p in files:
        with gzip.open(p,'rt',encoding='utf-8',newline='') as f:
            rd=csv.DictReader(f); hdr=rd.fieldnames or []
            extras|=set(hdr)-expected; missing|=expected-set(hdr)
            barrier_fields=[c for c in hdr if re.match(r'^(up|down)_.*atr_first_bar$',c)]
            tie_fields=[c for c in hdr if c.endswith('atr_same_bar_tie')]
            for r in rd:
                rows+=1; t=int(r['anchor_t']); s=r['symbol']; k=(t,s)
                if k in keys: duplicate+=1
                keys.add(k)
                if t>=FINAL_START: final_rows+=1
                if not finite(r.get('entry_open')) or float(r['entry_open'])<=0: bad_entry+=1
                full=int(r.get('full_48h_path_available') or 0)
                if not full:
                    incomplete+=1
                    if any((r.get(c) or '').strip() for c in barrier_fields+tie_fields): unsafe+=1
                for c in barrier_fields:
                    v=(r.get(c) or '').strip()
                    if v:
                        try:
                            q=int(v)
                            if not 1<=q<=192: bad_offsets+=1
                        except Exception:
                            bad_offsets+=1
                for c in tie_fields:
                    v=(r.get(c) or '').strip()
                    if not v:
                        continue
                    tag=c[:-len('atr_same_bar_tie')]
                    up=(r.get('up_'+tag+'atr_first_bar') or '').strip()
                    dn=(r.get('down_'+tag+'atr_first_bar') or '').strip()
                    try: tie=int(v)
                    except Exception:
                        tie_mismatch+=1; continue
                    should=int(bool(up and dn and up==dn))
                    if tie!=should: tie_mismatch+=1
    if rows!=EXPECTED_ROWS: err(errors,'PATH_ROW_COUNT',f'{rows} != {EXPECTED_ROWS}')
    if duplicate: err(errors,'PATH_DUPLICATE_KEYS',duplicate)
    if keys!=factor_keys: err(errors,'PATH_FACTOR_KEYSET_MISMATCH',f'missing={len(factor_keys-keys)} extra={len(keys-factor_keys)}')
    if final_rows: err(errors,'PATH_FINAL_CONTAMINATION',final_rows)
    if extras: err(errors,'PATH_UNPREREGISTERED_COLUMNS',sorted(extras))
    if missing: err(errors,'PATH_MISSING_PREREGISTERED_COLUMNS',sorted(missing))
    if bad_entry: err(errors,'PATH_BAD_ENTRY_OPEN',bad_entry)
    if bad_offsets: err(errors,'PATH_BAD_BARRIER_OFFSET',bad_offsets)
    if tie_mismatch: err(errors,'PATH_TIE_MISMATCH',tie_mismatch)
    if incomplete: warn(warnings,'PATH_INCOMPLETE_48H_ROWS',incomplete)
    if unsafe: err(errors,'PATH_INCOMPLETE_ROWS_HAVE_BARRIER_FACTS',unsafe)
    return {'rows':rows,'unique_keys':len(keys),'incomplete_48h_rows':incomplete,'unsafe_incomplete_barrier_rows':unsafe,'extra_columns':sorted(extras),'missing_columns':sorted(missing)}


def read_gene_registry(factor_header,errors,gene_spec):
    reg=GENE_DIR/'gene_registry.csv'; summ=GENE_DIR/'summary.json'; templ=GENE_DIR/'gene_templates.json'
    for p,code in ((reg,'GENE_REGISTRY_MISSING'),(summ,'GENE_SUMMARY_MISSING'),(templ,'GENE_TEMPLATES_MISSING')):
        if not p.exists(): err(errors,code,str(p))
    if not reg.exists() or not summ.exists() or not templ.exists(): return {}
    summary=json.load(open(summ)); rows=list(csv.DictReader(open(reg,encoding='utf-8'))); templates=json.load(open(templ))
    hard=set(gene_spec['hard_exclusions']); forb=[x.lower() for x in gene_spec['forbidden_sources']]
    bad=[]; unknown=[]; metadata_like=[]; other=[]
    for r in rows:
        c=r['source_column']; lc=c.lower()
        if c in hard or any(tok in lc for tok in forb): bad.append(c)
        if c not in factor_header: unknown.append(c)
        if r.get('family')=='other_causal': other.append(c)
        if any(tok in lc for tok in ('count','universe_n','eligible','selected','available','history_days')): metadata_like.append(c)
    if bad: err(errors,'GENE_FORBIDDEN_SOURCES',sorted(set(bad)))
    if unknown: err(errors,'GENE_UNKNOWN_FACTOR_COLUMNS',sorted(set(unknown)))
    if metadata_like: err(errors,'GENE_METADATA_LIKE_SOURCES',sorted(set(metadata_like)))
    if other: err(errors,'GENE_UNRESOLVED_OTHER_CAUSAL',sorted(set(other)))
    if int(summary.get('rows',-1))!=EXPECTED_ROWS: err(errors,'GENE_SUMMARY_ROW_COUNT',summary.get('rows'))
    if summary.get('factor_parent_artifact_id')!=10310887804: err(errors,'GENE_FACTOR_LINEAGE',summary.get('factor_parent_artifact_id'))
    if summary.get('path_parent_artifact_id')!=gene_spec['parents']['path_artifact_id']: err(errors,'GENE_DECLARED_PATH_LINEAGE',summary.get('path_parent_artifact_id'))
    for k in ('path_substrate_read','strategy_selection','future_labels_read','outcomes_read','final_holdout_read'):
        if summary.get(k) is not False: err(errors,'GENE_HYGIENE_FLAG',f'{k}={summary.get(k)!r}')
    if len(rows)!=summary.get('primitive_candidates'): err(errors,'GENE_REGISTRY_COUNT',f'{len(rows)} != {summary.get("primitive_candidates")}')
    if len(templates)!=summary.get('materialized_template_count'): err(errors,'GENE_TEMPLATE_COUNT',f'{len(templates)} != {summary.get("materialized_template_count")}')
    return {'primitive_rows':len(rows),'template_rows':len(templates),'other_causal':sorted(set(other)),'metadata_like':sorted(set(metadata_like))}


def summary_checks(errors,path_spec):
    ps=sorted(PATH_DIR.glob('summary_shard_*.json'))
    if len(ps)!=4: err(errors,'PATH_SUMMARY_COUNT',len(ps))
    expected_grid=[float(x) for x in path_spec['barrier_atr_multiples']]
    for p in ps:
        s=json.load(open(p))
        if s.get('final_holdout_read') is not False: err(errors,'PATH_SUMMARY_FINAL_FLAG',str(p))
        if s.get('strategy_selection_performed') is not False: err(errors,'PATH_SUMMARY_SELECTION_FLAG',str(p))
        got=[float(x) for x in s.get('preregistered_barrier_grid',[])]
        if got!=expected_grid: err(errors,'PATH_SUMMARY_BARRIER_GRID',{'file':str(p),'got':got,'expected':expected_grid})
        if s.get('incomplete_barrier_rows_quarantined') is not True: err(errors,'PATH_SUMMARY_QUARANTINE_FLAG',str(p))
        if s.get('implementation_fix_only') is not True: err(errors,'PATH_SUMMARY_FIX_FLAG',str(p))


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    errors=[]; warnings=[]
    audit_spec=json.load(open(SPEC)); path_spec=json.load(open(PATH_SPEC)); gene_spec=json.load(open(GENE_SPEC))
    if audit_spec.get('version')!='universal_factor_zoo_v14_environment_audit_v2': err(errors,'AUDIT_SPEC_VERSION',audit_spec.get('version'))
    factor_header,factor_keys,factor_diag=read_factor(errors)
    path_diag=read_paths(factor_keys,errors,warnings,path_spec)
    gene_diag=read_gene_registry(factor_header,errors,gene_spec)
    summary_checks(errors,path_spec)
    status='PASS' if not errors else 'NO_GO'
    result={'status':status,'errors':errors,'warnings':warnings,'factor':factor_diag,'path':path_diag,'genes':gene_diag,'artifact_bundle':audit_spec['parents'],'final_holdout_read':False,'strategy_selection_performed':False}
    (OUT/'summary.json').write_text(json.dumps(result,indent=2,sort_keys=True),encoding='utf-8')
    lines=['# Universal Factor Zoo v14 Environment Audit v2','',f'Status: **{status}**','',f'Errors: {len(errors)}',f'Warnings: {len(warnings)}','']
    for x in errors: lines.append(f"- ERROR `{x['code']}`: `{x['detail']}`")
    for x in warnings: lines.append(f"- WARNING `{x['code']}`: `{x['detail']}`")
    (OUT/'REPORT.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(result,indent=2,sort_keys=True))
    if errors: raise SystemExit(2)

if __name__=='__main__': main()
