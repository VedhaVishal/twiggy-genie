"""Run Genie over the dataset's 40 intents and score it (M6, D27, D28).

  uv run python evals/run.py                      # all 40 against http://localhost:8000
  uv run python evals/run.py --ids 1,4,5          # a subset
  uv run python evals/run.py --base-url https://<deployment>   # the one README run
  uv run python evals/run.py --label-sheet evals/results/<ts>.json   # make evals/labels.json
  uv run python evals/run.py --agreement evals/results/<ts>.json     # judge vs author labels

Default target is local uvicorn with DATABASE_URL on the TEST database. Needs ANTHROPIC_API_KEY
for the judge (the server needs its own for Genie).
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from evals import checks, driver, judge, report  # noqa: E402

RESULTS = ROOT / "evals" / "results"
LABELS = ROOT / "evals" / "labels.json"
DEFAULT_DATASET = r"D:\Twiggy_Dataset\twiggy_genie_v1"


def load_dataset(dataset_dir: Path) -> tuple[list[dict], dict[str, dict]]:
    intents = json.loads((dataset_dir / "intents.json").read_text(encoding="utf-8"))
    dishes = json.loads((dataset_dir / "dishes.json").read_text(encoding="utf-8"))
    return intents, {d["id"]: d for d in dishes}


def git_sha() -> str:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        )
        dirty = subprocess.run(
            ["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True
        ).stdout.strip()
        return out.stdout.strip() + ("+dirty" if dirty else "")
    except Exception:
        return "unknown"


def meta(base_url: str, backend: str, model: str | None = None) -> dict:
    from app.config import settings
    from app.genie.agent import load_prompt

    return {
        # The pid keeps parallel runs from overwriting each other's results.
        "timestamp": f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{os.getpid()}",
        "git_sha": git_sha(),
        "prompt_version": load_prompt()[0],
        # The CLI backend's model is the server's GENIE_CLI_MODEL, which this process can't see.
        "model": model or (settings.genie_model if backend == "api" else "cli, not recorded"),
        "judge_model": settings.judge_model,
        "base_url": base_url,
        "backend": backend,
    }


async def run_all(args, intents: list[dict], dishes: dict, meta_: dict) -> dict:
    base = args.base_url.rstrip("/")
    # The meta's judge_model, through the API when a key exists, else the local CLI (D41).
    judge_client = None
    if not args.no_judge:
        if os.environ.get("ANTHROPIC_API_KEY"):
            import anthropic

            judge_client = judge.ApiCompleter(anthropic.AsyncAnthropic(), meta_["judge_model"])
        else:
            judge_client = judge.CliCompleter(model=meta_["judge_model"])
    meta_["judge_backend"] = judge_client.backend if judge_client else "none"
    sem = asyncio.Semaphore(args.concurrency)
    out: list[dict] = []

    async with httpx.AsyncClient(timeout=httpx.Timeout(180.0)) as client:

        async def one(intent: dict) -> None:
            async with sem:
                run = await driver.run_intent(client, base, intent)
                verdicts, reasons, judge_cost = {}, {}, 0.0
                for key in checks.JUDGED:
                    if not intent["expect"].get(key):
                        continue
                    ok, _ = checks.judge_precondition(run, key, dishes)
                    if not ok or judge_client is None:
                        continue
                    v, why, cost = await judge.judge(judge_client, key, run)
                    verdicts[key], reasons[key], judge_cost = v, why, judge_cost + cost
                score = checks.score_run(run, dishes, verdicts)
                m = driver.metrics(run)
                out.append(
                    {
                        "run": run,
                        "score": checks.to_json(score),
                        "judge": {"verdicts": verdicts, "reasons": reasons, "cost_usd": judge_cost},
                        "summary": {
                            "id": intent["id"],
                            "text": intent["text"],
                            "success": score.success,
                            "violations": score.violations,
                            **m,
                        },
                    }
                )
                flag = "ok " if score.success else "FAIL"
                print(f"  #{intent['id']:>2} {flag} {intent['text'][:50]}", flush=True)

        await asyncio.gather(*(one(i) for i in intents))

    out.sort(key=lambda r: r["summary"]["id"])
    agg = report.aggregate([r["summary"] for r in out])
    agg["judge_cost_usd"] = round(sum(r["judge"]["cost_usd"] for r in out), 4)
    return {"meta": meta_, "aggregate": agg, "results": out}


def label_sheet(results_path: Path) -> None:
    """A sheet of up to 10 judged transcripts for the author to label. Drafts, if any are
    added by Claude, must carry "source": "claude-draft" until the author confirms."""
    data = json.loads(results_path.read_text(encoding="utf-8"))
    rows = []
    for r in data["results"]:
        for key, verdict in r["judge"]["verdicts"].items():
            rows.append(
                {
                    "intent_id": r["summary"]["id"],
                    "key": key,
                    "text": r["summary"]["text"],
                    "judge_verdict": verdict,
                    "judge_reason": r["judge"]["reasons"].get(key, ""),
                    "label": None,
                    "source": None,
                }
            )
    # Spread across templates so ten labels aren't ten copies of one request.
    seen, picked = set(), []
    for row in rows:
        if row["text"] not in seen:
            seen.add(row["text"])
            picked.append(row)
    picked += [r for r in rows if r not in picked]
    LABELS.write_text(
        json.dumps(
            {"source_results": results_path.name, "labels": picked[:10]},
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f'wrote {LABELS} ({len(picked[:10])} rows). Set label (true/false) and source: "author".')


def show_agreement(results_path: Path) -> None:
    data = json.loads(results_path.read_text(encoding="utf-8"))
    verdicts = {
        (r["summary"]["id"], k): v
        for r in data["results"]
        for k, v in r["judge"]["verdicts"].items()
    }
    labels = json.loads(LABELS.read_text(encoding="utf-8"))["labels"]
    print(json.dumps(report.agreement(verdicts, labels), indent=2))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--base-url", default=os.environ.get("EVAL_BASE_URL", "http://localhost:8000"))
    ap.add_argument("--ids", help="comma-separated intent ids (default: all)")
    ap.add_argument("--intents-file", help="run these intents instead of the dataset's 40")
    ap.add_argument("--dataset-dir", default=os.environ.get("DATASET_DIR", DEFAULT_DATASET))
    ap.add_argument("--concurrency", type=int, default=2)
    ap.add_argument("--no-judge", action="store_true", help="skip Haiku (judged keys then fail)")
    ap.add_argument("--model", help="model the target runs; recorded in the results")
    ap.add_argument(
        "--backend",
        help="Genie backend the target runs (api or cli); recorded in the results. "
        "Default: GENIE_BACKEND, else cli when no ANTHROPIC_API_KEY is set (D41)",
    )
    ap.add_argument("--label-sheet", type=Path)
    ap.add_argument("--agreement", type=Path)
    args = ap.parse_args()

    if args.label_sheet:
        label_sheet(args.label_sheet)
        return 0
    if args.agreement:
        show_agreement(args.agreement)
        return 0

    intents, dishes = load_dataset(Path(args.dataset_dir))
    if args.intents_file:  # e.g. evals/hinglish_intents.json: our own, same schema
        intents = json.loads(Path(args.intents_file).read_text(encoding="utf-8"))
    if args.ids:
        want = {int(x) for x in args.ids.split(",")}
        intents = [i for i in intents if i["id"] in want]
    from app.genie.settings import resolve_backend

    backend = args.backend or resolve_backend(
        os.environ.get("GENIE_BACKEND"), os.environ.get("ANTHROPIC_API_KEY")
    )
    meta_ = meta(args.base_url, backend, args.model)
    print(
        f"Running {len(intents)} intents against {args.base_url} "
        + "(prompt v"
        + meta_["prompt_version"]
        + ")"
    )

    result = asyncio.run(run_all(args, intents, dishes, meta_))
    RESULTS.mkdir(parents=True, exist_ok=True)
    stem = RESULTS / meta_["timestamp"]
    stem.with_suffix(".json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    md = report.markdown(result["aggregate"], meta_)
    stem.with_suffix(".md").write_text(md, encoding="utf-8")
    print("\n" + md)
    o = result["aggregate"]["overall"]
    print(f"Judge cost ${result['aggregate']['judge_cost_usd']}. Wrote {stem}.json / .md")
    return 0 if o["violations"] == 0 else 1


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    sys.exit(main())
