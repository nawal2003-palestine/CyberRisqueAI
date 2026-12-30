"""Prompt builders for each LLM pass.

System prompt = Detailed Prompt part B (analyst instructions)
              + the relevant part of the configuration (part A)
              + the task of this pass.
User prompt   = the data (case study chunk or consolidated fact base),
                always wrapped in tags and declared as DATA (prompt-injection defence).
"""
from __future__ import annotations

import json

from app.schemas.config_schema import AssessmentConfig


def _sanitize(text: str) -> str:
    """Prevent the document from closing our tags itself."""
    return text.replace("<case_study>", "(case_study)").replace("</case_study>", "(/case_study)") \
               .replace("<fact_base>", "(fact_base)").replace("</fact_base>", "(/fact_base)")


def _base(instructions: str, config: AssessmentConfig) -> str:
    return (f"{instructions.strip()}\n\n"
            f"=== ASSESSMENT CONFIGURATION ===\n"
            f"Assessment: {config.assessment.name}\n"
            f"Methodology: {config.assessment.methodology}\n"
            f"{config.scope_as_text()}\n"
            "The documents may be written in any language (for example French). Always write your "
            "answers (descriptions, scenarios, justifications) in English, but keep the names of systems, "
            "applications and organisations exactly as they appear in the documents.\n")


# ---------------------------------------------------------------- pass 1
def extraction_prompts(instructions: str, config: AssessmentConfig, chunk_text: str, document: str) -> tuple[str, str]:
    system = _base(instructions, config) + f"""
Asset categories: {", ".join(config.asset_categories)}

=== TASK: FACT EXTRACTION (pass 1) ===
Read the case study excerpt and extract FACTS only. Do not build risk scenarios yet.
Go through the excerpt sentence by sentence and extract EVERY fact of these types:
- context: organisation name, industry/activity, number of employees, number of customers,
  regulator, critical business services, IT team size. One fact per piece of information.
- asset: each system, server, database, application, network, device group, service or data set.
  List EACH server or system SEPARATELY (for example "SRV-01 core banking server" and
  "SRV-02 domain controller" are two different assets). Never group them as "five servers".
- control: an EXISTING security measure (firewall, antivirus, backup, password rules, VPN,
  policy...), even if it is weak. If it is weak, ALSO extract a separate weakness.
- weakness: a missing, insufficient or outdated measure, or a risky practice (no MFA,
  shared accounts, unsupported operating system, untested backups, flat network...).
- incident: a PAST security event with a date or a description of what happened.
- threat: a threat source mentioned explicitly that is not a past incident.
Rules:
- "quote" must be copied EXACTLY from the excerpt (max 2 sentences, no paraphrase).
- "page" is the number of the closest [Page N] marker before the quote.
- For control, weakness and incident facts, ALWAYS fill "related_asset" with the system
  concerned when the text names or implies one (e.g. "SRV-01 core banking server",
  "all user accounts", "internal network", "employees").
- Use the same asset name every time you refer to the same system.
- A typical page of a case study contains 8 to 20 facts. Do not stop after the first few.
"""
    user = (f"Document: {document}\n"
            f"<case_study>\n{_sanitize(chunk_text)}\n</case_study>\n\n"
            "Return the facts as JSON.")
    return system, user


def sentence_extraction_prompts(instructions: str, config: AssessmentConfig, sentences: list[tuple[int, int, str]],
                                document: str) -> tuple[str, str]:
    """Extraction mode 'sentences': the LLM labels numbered sentences instead of copying quotes."""
    system = _base(instructions, config) + f"""
Asset categories: {", ".join(config.asset_categories)}

=== TASK: FACT EXTRACTION BY SENTENCE (pass 1) ===
You receive numbered sentences [S1], [S2]... from the case study. For EACH sentence, decide which
facts it states and return them with the sentence number in "sentence_id".
Fact types:
- context: organisation name, industry, number of employees or customers, regulator, critical
  business services, IT team, budget, projects.
- asset: a system, server, database, application, network, device group, service or data set.
  One fact per system: "SRV-01 core banking server" and "SRV-02 domain controller" are two assets.
- control: an EXISTING security measure (firewall, antivirus, backup, password rules, VPN, logs,
  policy...), even if it is weak.
- weakness: a missing, insufficient or outdated measure or a risky practice (no MFA, shared
  administrator account, unsupported operating system, untested backup, flat network...).
- incident: a PAST security event (it has a date or says what happened).
- threat: a threat source that is not a past incident.
Rules:
- A sentence can give several facts: an existing but weak measure is a control AND a weakness.
- A sentence that gives no useful fact is simply skipped.
- "description": ONLY for an asset fact: its short name (max 8 words, e.g. "SRV-01 core banking
  server"). For every other type leave "description" empty (""): the sentence itself is kept
  as the description, so do not rewrite it. Exception: when ONE sentence states several
  different facts of the same type (two weaknesses, for example), give one fact for each with
  a short description of each. Keep answers short: it makes the analysis faster.
- "related_asset": for control, weakness and incident facts, the system concerned
  (e.g. "SRV-01 core banking server", "All user accounts", "Internal network", "Employees").
  Always use the same name for the same system.
"""
    lines = "\n".join(f"[S{sid}] (page {page}) {_sanitize(text)}" for sid, page, text in sentences)
    user = f"Document: {document}\n<case_study>\n{lines}\n</case_study>\n\nReturn the facts as JSON."
    return system, user


# ---------------------------------------------------------------- pass 2a
def context_prompts(instructions: str, config: AssessmentConfig, facts: list[dict], assets: list[dict],
                    excerpt: str = "") -> tuple[str, str]:
    system = _base(instructions, config) + f"""
Criticality levels: {", ".join(config.criticality_levels)}

=== TASK: CONTEXT ESTABLISHMENT AND ASSET CLASSIFICATION (pass 2a) ===
Using the fact base AND the opening excerpt of the case study:
1. Describe the organisation context: its exact name, industry, size (employees, customers),
   main activities and critical services, as written in the documents. Write "unknown" only
   when the documents really say nothing about it.
2. For EVERY asset in the asset inventory (use the exact asset_id), give:
   - its category (one of: {", ".join(config.asset_categories)});
   - its criticality: "Critical" if it supports a critical business service or stores customer,
     financial or authentication data; "High" if its loss seriously disrupts the business;
     otherwise "Medium" or "Low";
   - its Confidentiality / Integrity / Availability requirements (Low, Medium, High);
   - a one-sentence justification.
3. List information gaps: information an analyst needs but that the documents do NOT give.
   Never list as a gap something the documents state clearly (for example, if the text says
   MFA is not implemented, MFA is NOT a gap). Maximum 8 gaps, each one short.
"""
    user = (f"<case_study>\nOPENING EXCERPT:\n{_sanitize(excerpt)}\n</case_study>\n\n"
            f"<fact_base>\nASSET INVENTORY:\n{json.dumps(assets, indent=1)}\n\n"
            f"FACTS:\n{json.dumps(facts, indent=1)}\n</fact_base>\n\nReturn the JSON.")
    return system, user


# ---------------------------------------------------------------- pass 2b
def scenario_prompts(instructions: str, config: AssessmentConfig, facts: list[dict], assets: list[dict],
                     weaknesses: list[dict] | None = None) -> tuple[str, str]:
    system = _base(instructions, config) + f"""
{config.scales_as_text()}

=== TASK: RISK SCENARIO CONSTRUCTION (pass 2b) ===
Using ONLY the fact base, build realistic risk scenarios.
- threat_actor = WHO or WHAT causes the harm: e.g. "External cybercriminal", "Ransomware group",
  "Malicious insider", "Careless employee", "Hardware failure", "Power outage".
  It is NEVER an event such as "phishing emails" (that is the threat_event).
- threat_event = WHAT happens (phishing, credential theft, ransomware encryption, exploitation
  of an unpatched server, data exfiltration, disk failure...).
- Each scenario links ONE asset (exact asset_id), a threat actor, a threat event, the exploited
  vulnerability (a weakness from the facts) and the consequences.
- Choose the MOST relevant and critical asset for each scenario. Do NOT repeat the same scenario
  for several assets.
- Cover the different weaknesses: every important weakness should appear in at least one scenario.
  Combine weaknesses when they make an attack possible together (e.g. no MFA + shared admin account).
- Cite the IDs of the supporting facts (weaknesses, incidents, assets) in evidence_fact_ids.
- Consider existing controls when estimating likelihood; past incidents increase likelihood.
- Propose likelihood and impact on the scales above, with justifications that cite facts.
- Do not calculate scores or levels.
- Choose the most plausible threat actor for each scenario from the facts: an external
  cybercriminal for phishing or internet attacks, a hardware failure for a disk failure, a careless
  employee for a USB infection. Use "Malicious insider" only if the document suggests it.
- Use the WHOLE scales and calibrate: likelihood 5 only for a weakness that was already exploited
  in a past incident; impact 5 only for a stop of a critical service > 3 days or a mass breach.
  Most scenarios should NOT get 5 x 5.
- Be concise: scenario in 2 sentences, at most 3 consequences, justifications in 1 sentence.
- Build EXACTLY ONE scenario for EACH weakness in "WEAKNESSES TO COVER" and put its id in
  weakness_fact_id. Two scenarios must never have the same threat_event AND the same scenario text.
"""
    weak = weaknesses if weaknesses is not None else [f for f in facts if f.get("type") == "weakness"]
    if not weak:     # documents that describe no explicit weakness: work from threats, incidents and assets
        system += ("\nNo explicit weakness was found in the documents. Build 5 to 8 realistic scenarios from the "
                   "incidents, threats, controls and assets of the fact base (set weakness_fact_id to 0), and say "
                   "in the vulnerability field which missing or insufficient measure makes each scenario possible.\n")
    user = (f"<fact_base>\nASSET INVENTORY:\n{json.dumps(assets, indent=1)}\n\n"
            f"FACTS:\n{json.dumps(facts, indent=1)}\n\n"
            f"WEAKNESSES TO COVER:\n{json.dumps(weak, indent=1)}\n</fact_base>\n\nReturn the JSON.")
    return system, user


# ---------------------------------------------------------------- pass 3
def treatment_prompts(instructions: str, config: AssessmentConfig, risks: list[dict],
                      catalogue: list[dict], controls_in_place: list[dict]) -> tuple[str, str]:
    cat = "\n".join(f"{c['ref']} {c['title']}" for c in catalogue)
    system = _base(instructions, config) + f"""
{config.scales_as_text()}
Treatment options: {", ".join(config.treatment.options)}
Maximum controls per risk: {config.treatment.max_controls_per_risk}

ISO/IEC 27001:2022 ANNEX A CONTROL CATALOGUE (use ONLY these references):
{cat}

=== TASK: RISK TREATMENT (pass 3) ===
For EVERY risk given (use the exact risk_id):
- choose the treatment option;
- choose 2 to 4 controls from the catalogue. Each risk comes with "suggested_controls" chosen by
  the system for its keywords: prefer them when they address the vulnerability;
- for each control explain in one sentence which vulnerability it fixes and how;
- do not propose a control that is already in place unless it must be improved (say so);
- write a concrete action;
- propose the EXPECTED residual likelihood and impact. Controls that prevent an attack lower the
  likelihood; the impact stays the SAME unless a control limits the consequences (backup,
  redundancy, segmentation, encryption, incident response);
- list secondary risks created by the treatment (empty list if none);
- suggest a risk owner and an action owner (job roles, not names).
- Be concise: action in 1-2 sentences, one sentence per control and per justification.
"""
    user = (f"<fact_base>\nEXISTING CONTROLS:\n{json.dumps(controls_in_place, indent=1)}\n\n"
            f"RISKS TO TREAT:\n{json.dumps(risks, indent=1)}\n</fact_base>\n\nReturn the JSON.")
    return system, user
