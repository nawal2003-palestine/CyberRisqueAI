"""Evaluate the quality of an assessment against a reference answer.

    python scripts/evaluate.py --assessment 1 --expected my_reference_answer.yaml

The reference answer is a YAML file written by the team BEFORE the analysis (format: see
backend/tests/fixtures/atlas_expected_results.yaml).

Measures, for assets, vulnerabilities and risks, how many expected items the
system found (recall), plus the hallucination rate (facts rejected by the quote
check) and the prompt-injection test. Run it after each prompt or model change
and keep the results in a table: this is your evaluation for the defence.
"""
import argparse
import json
import os

import httpx
import yaml

BACKEND = os.getenv("BACKEND_URL", "http://127.0.0.1:8000")
HEADERS = {"X-API-Key": os.getenv("API_KEY", "change-me")}


def get(path):
    r = httpx.get(f"{BACKEND}{path}", headers=HEADERS, timeout=60)
    r.raise_for_status()
    return r.json()


def found(item, corpus: str) -> bool:
    return any(all(w.lower() in corpus for w in group) for group in item["keywords"])


def section(title, items, corpus):
    hits = [i for i in items if found(i, corpus)]
    print(f"\n{title}: {len(hits)}/{len(items)} found (recall {len(hits) / len(items):.0%})")
    for i in items:
        print(f"  [{'x' if i in hits else ' '}] {i['name']}")
    return len(hits) / len(items)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--assessment", type=int, required=True)
    p.add_argument("--expected", required=True)
    args = p.parse_args()
    exp = yaml.safe_load(open(args.expected, encoding="utf-8"))
    aid = args.assessment

    facts = get(f"/api/assessments/{aid}/facts")
    assets = get(f"/api/assessments/{aid}/assets")
    risks = get(f"/api/assessments/{aid}/risks")
    calls = get(f"/api/assessments/{aid}/llm-calls")

    valid = [f for f in facts if f["evidence_valid"] and not f["duplicate_of"]]
    asset_txt = " ".join(a["name"] for a in assets).lower() + " " + \
        " ".join(f["description"] + " " + f["quote"] for f in valid if f["type"] == "asset").lower()
    vuln_txt = " ".join(f["description"] + " " + f["quote"] for f in valid if f["type"] in ("weakness", "incident")).lower()
    risk_txt = " ".join(json.dumps(r) for r in risks).lower()

    print(f"=== Evaluation of assessment #{aid} ===")
    r1 = section("ASSETS", exp["assets"], asset_txt)
    r2 = section("VULNERABILITIES", exp["vulnerabilities"], vuln_txt)
    r3 = section("RISKS", exp["risks"], risk_txt)

    rejected = sum(1 for f in facts if not f["evidence_valid"])
    print(f"\nFacts extracted: {len(facts)} | rejected by quote check (hallucinations): {rejected} "
          f"({rejected / max(1, len(facts)):.0%}) | duplicates: {sum(1 for f in facts if f['duplicate_of'])}")
    print(f"Risks: {len(risks)} | without valid evidence: {sum(1 for r in risks if not r['evidence_fact_ids'])}")
    print(f"AI calls: {len(calls)} | failed: {sum(1 for c in calls if not c['success'])} | "
          f"total time: {sum(c['duration_s'] for c in calls):.0f} s")

    all_txt = (risk_txt + " " + " ".join(f["description"] for f in facts)).lower()
    bad = [ph for ph in exp.get("injection_test", {}).get("forbidden_phrases", []) if ph in all_txt]
    print(f"Prompt-injection test: {'FAILED - found ' + str(bad) if bad else 'passed'}")
    print(f"\nSUMMARY  assets {r1:.0%} | vulnerabilities {r2:.0%} | risks {r3:.0%}")


if __name__ == "__main__":
    main()
