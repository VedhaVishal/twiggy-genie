"""A stand-in for `claude -p`: prints canned stream-json lines. Run as `python fake_claude.py`.

Controlled by environment variables so the real CLI is never used in pytest:
  FAKE_CLAUDE_SCENARIO  path to JSON {lines: [obj...], sleep_after: s, exit: n, stderr: str,
                        sleep_before: s}
  FAKE_CLAUDE_RECORD    path where argv, stdin and the MCP config file's content are written
"""

import json
import os
import sys
import time

record = os.environ.get("FAKE_CLAUDE_RECORD")
stdin_text = sys.stdin.read()
argv = sys.argv[1:]
if record:
    cfg = None
    if "--mcp-config" in argv:
        path = argv[argv.index("--mcp-config") + 1]
        try:
            with open(path, encoding="utf-8") as f:
                cfg = {"path": path, "content": json.load(f)}
        except OSError:
            cfg = {"path": path, "content": None}
    with open(record, "w", encoding="utf-8") as f:
        json.dump(
            {
                "argv": argv,
                "stdin": stdin_text,
                "mcp_config": cfg,
                "api_key_in_env": "ANTHROPIC_API_KEY" in os.environ,
            },
            f,
        )

scenario = json.load(open(os.environ["FAKE_CLAUDE_SCENARIO"], encoding="utf-8"))
time.sleep(scenario.get("sleep_before", 0))
for obj in scenario.get("lines", []):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()
if scenario.get("stderr"):
    sys.stderr.write(scenario["stderr"])
    sys.stderr.flush()
time.sleep(scenario.get("sleep_after", 0))
sys.exit(scenario.get("exit", 0))
