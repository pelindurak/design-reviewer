"""Run every test script with the agent's Python environment.

From the repo root:  fetch-agent/.venv/Scripts/python tests/run_all.py   (Windows)
                     fetch-agent/.venv/bin/python tests/run_all.py       (macOS/Linux)
"""
import pathlib
import subprocess
import sys

here = pathlib.Path(__file__).resolve().parent
failed = []
for test in sorted(here.glob("test_*.py")):
    print(f"=== {test.name}", flush=True)
    if subprocess.run([sys.executable, str(test)]).returncode != 0:
        failed.append(test.name)

print("\nFAILED: " + ", ".join(failed) if failed else "\nAll test scripts passed.")
sys.exit(1 if failed else 0)
