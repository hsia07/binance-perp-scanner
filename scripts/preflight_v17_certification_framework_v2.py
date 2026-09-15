#!/usr/bin/env python3
import argparse, hashlib, json, pathlib

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--spec',required=True); ap.add_argument('--out',required=True)
    a=ap.parse_args(); p=pathlib.Path(a.spec); d=json.loads(p.read_text())
    assert d['status']=='PREREGISTERED_BEFORE_SEARCH'
    assert d['final_holdout_read'] is False and d['v14_final_reuse'] is False
    assert d['search_contract']['full_search_required_for_every_world']
    assert d['search_contract']['selection_and_validation_run_for_null_worlds']
    assert d['search_contract']['no_optional_stopping'] and d['search_contract']['no_midrun_peeking']
    assert d['search_contract']['random_baseline_equal_compute']
    e=d['execution']; assert e['evaluations_per_world']==e['islands']*e['population_per_island']*e['generations']==3840
    assert e['primary_real_world']=='real:0000' and e['validation_may_select_candidate'] is False
    assert d['worlds']['null_symbolwise_circular']['count']==500
    assert d['worlds']['null_within_month']['count']==500
    assert d['worlds']['no_edge_fake']['count']==100
    assert d['null_statistics']['binding_family']=='maximum_family_p'
    assert d['candidate_gates']['null_certification']['maximum_binding_p']==0.02
    assert d['candidate_gates']['null_certification']['maximum_fake_world_false_king_rate']==0.05
    assert d['governance']['automatic_restart'] is False
    assert 'selection' in d['candidate_gates'] and 'validation' in d['candidate_gates']
    result={'status':'PASS','spec_sha256':hashlib.sha256(p.read_bytes()).hexdigest(),'final_holdout_read':False,'full_null_rescore_only':False,'fixed_null_worlds':1000,'fake_worlds':100,'equal_compute':True,'restart_requires_review':True}
    pathlib.Path(a.out).write_text(json.dumps(result,indent=2,sort_keys=True)+'\n'); print(json.dumps(result,indent=2,sort_keys=True))
if __name__=='__main__': main()

