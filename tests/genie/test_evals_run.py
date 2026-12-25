from types import SimpleNamespace

import pytest

from evals import run


@pytest.mark.parametrize("model", ["claude-sonnet-5-5", "claude-haiku-5-5"])
async def test_cli_judge_uses_the_model_the_report_names(monkeypatch, model):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    built = []

    def fake(**kw):
        built.append(kw)
        return SimpleNamespace(backend="cli")

    monkeypatch.setattr(run.judge, "CliCompleter", fake)
    args = SimpleNamespace(base_url="http://x", no_judge=False, concurrency=1)
    out = await run.run_all(args, [], {}, {"judge_model": model})
    assert built == [{"model": model}] and out["meta"]["judge_model"] == model
