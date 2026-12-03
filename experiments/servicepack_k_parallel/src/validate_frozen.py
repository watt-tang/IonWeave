#!/usr/bin/env python3
"""Validate every frozen schedule's membership, alpha and Skyline invariants."""
from __future__ import annotations
import json,sys
from pathlib import Path
HERE=Path(__file__).resolve().parents[1]
ROOT=HERE.parents[1]
sys.path.insert(0,str(HERE/"src"))
from common import load_cases
from k_schedulers import validate_schedule

METHODS=("B0_CircPack","B1_CircPack_OptTrap","B2b_GateLPT_Cutoff",
         "A1_FastF_NoRefine","A2_FastF_Full")
def main():
    cases=load_cases();checked=0
    for case in cases:
        for method in METHODS:
            validate_schedule(case,case["schedules"][method]);checked+=1
    result={"frozen_queues":len(cases),"methods":len(METHODS),
            "schedules_checked":checked,"valid":True,
            "checks":["each tenant exactly once","CX totals","alpha crossing/terminal semantics",
                      "placement mapping width and Trap","per-ion Skyline lifetime non-overlap"]}
    path=HERE/"results"/"frozen_schedule_validation.json"
    path.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2))
if __name__=="__main__":main()
