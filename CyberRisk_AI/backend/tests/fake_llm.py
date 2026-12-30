"""A fake LLM used ONLY in automated tests, so the whole pipeline can be tested
without Ollama. It answers with realistic structured data built from the text
it receives (keyword rules), including some deliberate mistakes (a hallucinated
quote, an unknown Annex A control, out-of-scale values) to test the validators."""
import re

import json

from app.schemas.llm_schemas import (AssetClassification, ContextAnalysis, ExtractedFact, FactExtraction,
                                     LabelledFact, OrganisationContext, ProposedControl, RiskScenarioOut,
                                     ScenarioAnalysis, SentenceExtraction, TreatmentAnalysis, TreatmentOut)

RULES = [  # (keyword regex, type, related asset)
    (r"SRV-01 hosts", "asset", "SRV-01 core banking server"),
    (r"SRV-02 is", "asset", "SRV-02 domain controller"),
    (r"SRV-03 is", "asset", "SRV-03 email server"),
    (r"SRV-04 hosts", "asset", "SRV-04 HR and payroll server"),
    (r"SRV-05 is", "asset", "SRV-05 file server"),
    (r"customer web portal", "asset", "Customer web portal"),
    (r"perimeter firewall", "control", "Internal network"),
    (r"antivirus solution", "control", "Workstations"),
    (r"Multi-factor authentication is not implemented", "weakness", "SRV-02 domain controller"),
    (r"share the same domain administrator", "weakness", "SRV-02 domain controller"),
    (r"installed manually", "weakness", "SRV-01 core banking server"),
    (r"2012 R2", "weakness", "SRV-01 core banking server"),
    (r"restoration has never been tested", "weakness", "SRV-01 core banking server"),
    (r"network is flat", "weakness", "Internal network"),
    (r"no security monitoring", "weakness", "Internal network"),
    (r"phishing emails", "incident", "SRV-03 email server"),
    (r"never received cybersecurity awareness", "weakness", "Employees"),
    (r"employs 180 people", "context", None),
]


def _page_of(text: str, pos: int) -> int:
    pages = [(m.start(), int(m.group(1))) for m in re.finditer(r"\[Page (\d+)\]", text)]
    page = pages[0][1] if pages else 1
    for start, num in pages:
        if start <= pos:
            page = num
    return page


class FakeLLM:
    model = "fake-llm"

    def __init__(self):
        self.calls = []
        self.scenario_calls = 0
        self.prompts = []

    num_ctx = None          # set it to check that every prompt fits, as the real client does

    def generate(self, stage, system, user, schema):
        if self.num_ctx:
            from app.llm.client import OUTPUT_TOKEN_RESERVE, ContextTooLongError, estimate_tokens
            size = estimate_tokens(system) + estimate_tokens(user)
            self.max_prompt = max(getattr(self, "max_prompt", 0), size)
            if size + OUTPUT_TOKEN_RESERVE > self.num_ctx:
                raise ContextTooLongError(f"{stage}: ~{size} tokens > num_ctx={self.num_ctx}")
        self.calls.append(stage)
        self.prompts.append((stage, user))
        return getattr(self, f"_{stage}")(system, user)

    # pass 1
    def _extract(self, system, user):
        text = user.split("<case_study>")[1].split("</case_study>")[0]
        if re.search(r"^\[S\d+\]", text.strip()):
            return self._extract_sentences(text)
        facts = []
        flat = re.sub(r"\[Page \d+\]", lambda m: m.group(0).replace("[", "{").replace("]", "}"), text)
        flat = flat.replace("\n", " ")
        for sentence_match in re.finditer(r"[^.{}]+\.", flat):
            sentence = sentence_match.group(0).strip()
            for pattern, ftype, asset in RULES:
                if re.search(pattern, sentence, re.I):
                    facts.append(ExtractedFact(type=ftype, description=sentence[:120], related_asset=asset,
                                               asset_category="Hardware" if ftype == "asset" else None,
                                               confidence="confirmed", quote=sentence,
                                               page=_page_of(text, sentence_match.start())))
        if "[Page 1]" in text:   # deliberate hallucination: must be rejected by the evidence check
            facts.append(ExtractedFact(type="control", description="Data is encrypted with AES-256",
                                       related_asset="SRV-01 core banking server", confidence="confirmed",
                                       quote="All databases are encrypted at rest with AES-256 keys stored in an HSM.",
                                       page=1))
        return FactExtraction(facts=facts)

    def _extract_sentences(self, text):
        facts = []
        for m in re.finditer(r"^\[S(\d+)\] \(page \d+\) (.*)$", text, re.M):
            sid, sentence = int(m.group(1)), m.group(2)
            for pattern, ftype, asset in RULES:
                if re.search(pattern, sentence, re.I):
                    # deliberate mistake: the MFA weakness is labelled as an asset (must be corrected)
                    wrong = ftype == "weakness" and "Multi-factor" in sentence
                    facts.append(LabelledFact(sentence_id=sid, type="asset" if wrong else ftype,
                                              # fast mode: like the real model, no description for
                                              # controls and incidents (the sentence is used instead)
                                              description=("No multi-factor authentication implemented" if wrong
                                                           else "" if ftype in ("control", "incident")
                                                           else sentence[:120]),
                                              related_asset=None if wrong else asset,
                                              asset_category="Hardware" if ftype == "asset" else None,
                                              confidence="confirmed"))
        facts.append(LabelledFact(sentence_id=9999, type="control", description="Invented sentence",
                                  confidence="confirmed"))          # unknown sentence id -> ignored
        return SentenceExtraction(facts=facts)

    # pass 2a
    def _context(self, system, user):
        codes = re.findall(r'"asset_id": "(A\d+)"', user)
        return ContextAnalysis(
            context=OrganisationContext(organisation_name="Atlas MicroFinance", industry="Microfinance",
                                        size="180 employees", main_activities="Loans, savings, mobile payments",
                                        critical_services=["Loan processing", "Customer payments"],
                                        summary="Fictional microfinance institution with a small head-office server room."),
            assets=[AssetClassification(asset_id=c, criticality="Critical" if i == 0 else "High",
                                        confidentiality="High", integrity="High", availability="Medium",
                                        justification="Test classification") for i, c in enumerate(codes)],
            information_gaps=["Is there an incident response plan?", "What is the patch status of the servers?"])

    # pass 2b
    def _scenarios(self, system, user):
        self.scenario_calls += 1
        weak = json.loads(user.split("WEAKNESSES TO COVER:\n")[1].split("\n</fact_base>")[0])
        codes = re.findall(r'"asset_id": "(A\d+)"', user.split("FACTS:")[0])
        first_call = self.scenario_calls == 1
        if first_call:
            weak = weak[: max(1, len(weak) // 2)]            # leaves weaknesses for the coverage call
        out = []
        for n, w in enumerate(weak):
            asset = w.get("asset_id") or (codes[0] if codes else "A01")
            desc = w["description"]
            out.append(RiskScenarioOut(
                weakness_fact_id=w["id"], asset_id=asset, threat_actor="Cybercriminal",
                threat_event=f"Exploitation of: {desc[:40]}",
                vulnerability=desc, scenario=f"An attacker exploits '{desc[:60]}' to compromise {asset}.",
                consequences=["Data breach", "Service interruption"], cia_affected=["C", "A"],
                likelihood=6 if (n == 0 and first_call) else 4 - n % 3, likelihood_justification="Test",
                impact=5 - n % 2, impact_justification="Test", evidence_fact_ids=[w["id"]]))
        if first_call and out:
            copy = out[0].model_copy(update={"asset_id": codes[-1] if codes else "A01", "weakness_fact_id": 0})
            out.append(copy)                                  # same scenario copied on another asset -> merged
            out.append(RiskScenarioOut(asset_id="A99", threat_actor="x", threat_event="x", vulnerability="x",
                                       scenario="x", consequences=[], cia_affected=["C"], likelihood=1,
                                       likelihood_justification="", impact=1, impact_justification="",
                                       evidence_fact_ids=[]))   # unknown asset -> dropped
        return ScenarioAnalysis(scenarios=out)

    # pass 3
    def _treat(self, system, user):
        ids = re.findall(r'"risk_id": "(RS-\d+)"', user)
        out = []
        for i, rid in enumerate(ids):
            out.append(TreatmentOut(
                risk_id=rid, option="Reduce",
                controls=[ProposedControl(ref="8.5", rationale="MFA blocks stolen passwords"),
                          ProposedControl(ref="A.8.8", rationale="Patch management"),
                          ProposedControl(ref="9.99", rationale="Invented control")],      # must be removed
                action_summary="Deploy MFA and a patch management process.",
                residual_likelihood=2, residual_impact=6 if i == 0 else 4,                 # 6 > initial -> corrected
                residual_justification="Test", secondary_risks=["MFA lock-out of administrators"],
                suggested_risk_owner="IT Manager", suggested_action_owner="System Administrator"))
        return TreatmentAnalysis(treatments=out)
