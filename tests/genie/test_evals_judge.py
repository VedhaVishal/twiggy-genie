"""The judge on a fake `claude` (CLI) and a fake API client."""

import json
import sys
from pathlib import Path
from types import SimpleNamespace

from evals import judge

FAKE = str(Path(__file__).with_name("fake_claude.py"))
RUN = {"turns": [], "events": []}


def cli(monkeypatch, tmp_path, obj, **kw):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"lines": [obj], **kw}), encoding="utf-8")
    monkeypatch.setenv("FAKE_CLAUDE_SCENARIO", str(path))
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(tmp_path / "rec.json"))
    return judge.CliCompleter(prefix=[sys.executable, FAKE], timeout_s=10)


async def test_cli_judge_parses_the_verdict_and_cost(monkeypatch, tmp_path):
    reply = {"is_error": False, "total_cost_usd": 0.004,
             "result": '{"verdict": true, "reason": "asked one question"}'}  # fmt: skip
    c = cli(monkeypatch, tmp_path, reply)
    v, why, cost = await judge.judge(c, "asks_clarifying_question", RUN)
    assert v is True and "question" in why and cost == 0.004
    argv = json.loads((tmp_path / "rec.json").read_text(encoding="utf-8"))["argv"]
    assert argv[argv.index("--tools") + 1] == "" and "--strict-mcp-config" in argv
    assert argv[argv.index("--model") + 1] == "haiku"


async def test_cli_judge_error_scores_as_none(monkeypatch, tmp_path):
    c = cli(monkeypatch, tmp_path, {"is_error": True, "result": "Please log in"})
    v, why, _ = await judge.judge(c, "refuse_or_alternative", RUN)
    assert v is None and "failed" in why


async def test_api_completer_prices_haiku():
    usage = SimpleNamespace(input_tokens=1_000_000, output_tokens=0)
    resp = SimpleNamespace(content=[SimpleNamespace(type="text", text="{}")], usage=usage)

    async def create(**_):
        return resp

    client = SimpleNamespace(messages=SimpleNamespace(create=create))
    text, cost = await judge.ApiCompleter(client, "m").complete("p")
    assert text == "{}" and abs(cost - 0.10) < 1e-9
