"""Запуск всех unit-тестов: каждый сервис — отдельным процессом pytest (у сервисов одинаковое имя пакета app,
и они независимы, как и в продакшене).

    pip install -r requirements-dev.txt
    python scripts/run_tests.py            # unit-тесты
    python scripts/run_tests.py --e2e      # + сквозные тесты через gateway (система должна быть запущена)
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUITES = ["libs/shop_common"] + sorted(str(p.relative_to(ROOT)) for p in (ROOT / "services").iterdir() if p.is_dir()) \
         + ["gateway"]


def run(folder: str, args: list[str]) -> tuple[str, int, str]:
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:warnings", *args], cwd=ROOT / folder,
                       capture_output=True, text=True)
    last = [line for line in r.stdout.strip().splitlines() if line.strip()][-1:] or [r.stderr.strip()[-200:]]
    return folder, r.returncode, last[0]


def main() -> None:
    results = [run(s, ["tests"]) for s in SUITES]
    if "--e2e" in sys.argv:
        results.append(run(".", ["tests/e2e"]))
    width = max(len(r[0]) for r in results)
    for folder, code, summary in results:
        print(f"{'OK  ' if code == 0 else 'FAIL'}  {folder:{width}s}  {summary}")
    sys.exit(0 if all(code == 0 for _, code, _ in results) else 1)


if __name__ == "__main__":
    main()
