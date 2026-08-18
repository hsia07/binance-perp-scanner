"""
STAGE1_V2_OUTCOME_CALIBRATION_M1 - forward-outcome measurement
infrastructure for the FROZEN Stage1 V2 shadow candidate generator.

This package never modifies scanner_v2.scoring / .features / .config /
.gates / .setup_family - see freeze.py, whose manifest hash of those files
is asserted unchanged by tests/test_stage1_v2_calibration.py. It only
observes candidates V2 already produced, records what actually happened to
price afterward, and reports the observation - it does not select a
threshold, does not change a weight, and does not claim edge.
"""
