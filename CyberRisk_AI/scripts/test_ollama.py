"""Quick check that Ollama + the chosen model work with our prompts (no Docker needed).

    cd backend
    python ../scripts/test_ollama.py                 # uses OLLAMA_MODEL or qwen2.5:7b
    python ../scripts/test_ollama.py --model llama3.1:8b

It sends the first chunk of the Atlas sample case study to the model (pass 1,
fact extraction), verifies the quotes and prints the result and the duration.
Use it to compare models on your computer.
"""
import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.ingestion.chunker import chunk_pages  # noqa: E402
from app.ingestion.parser import parse_document  # noqa: E402
from app.llm import prompts  # noqa: E402
from app.llm.client import OllamaClient  # noqa: E402
from app.schemas.config_schema import load_config  # noqa: E402
from app.schemas.llm_schemas import FactExtraction  # noqa: E402
from app.validation.evidence import verify_quote  # noqa: E402


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--document", help="PDF or DOCX to test (default: built-in sample)")
    p.add_argument("--model", default=os.getenv("OLLAMA_MODEL", "qwen2.5:7b"))
    p.add_argument("--url", default=os.getenv("OLLAMA_URL_HOST", "http://localhost:11434"))
    p.add_argument("--num-ctx", type=int, default=8192)
    args = p.parse_args()

    client = OllamaClient(args.url, args.model, num_ctx=args.num_ctx)
    health = client.health()
    if not health["reachable"]:
        sys.exit(f"Ollama not reachable at {args.url}: is the Ollama application running?")
    if not health["model_available"]:
        sys.exit(f"Model {args.model} not found. Run:  ollama pull {args.model}\nAvailable: {health['models']}")

    config = load_config(ROOT / "config" / "assessment_config.yaml")
    instructions = (ROOT / "config" / "analyst_instructions.md").read_text(encoding="utf-8")
    pdf = Path(args.document) if args.document else ROOT / "backend" / "tests" / "fixtures" / "atlas_microfinance_case_study.pdf"
    doc = parse_document(pdf.read_bytes(), pdf.name)
    chunks = chunk_pages([(pg.number, pg.text) for pg in doc.pages], config.llm.chunk_tokens, config.llm.chunk_overlap_tokens)
    pages = {pg.number: pg.text for pg in doc.pages}

    system, user = prompts.extraction_prompts(instructions, config, chunks[0].text, pdf.name)
    print(f"Model {args.model} - sending {len(system) + len(user)} characters (pages {chunks[0].page_start}-{chunks[0].page_end})...")
    start = time.time()
    result = client.generate("extract", system, user, FactExtraction)
    print(f"Answer in {time.time() - start:.1f} s - {len(result.facts)} facts\n")
    ok = 0
    for f in result.facts:
        valid, score, page = verify_quote(f.quote, pages, f.page, config.evidence.quote_match_threshold)
        ok += valid
        print(f"[{'OK ' if valid else 'BAD'} {score:5.1f}%] {f.type:9} p.{f.page} {f.description[:80]}")
    print(f"\nValid quotes: {ok}/{len(result.facts)}")


if __name__ == "__main__":
    main()
