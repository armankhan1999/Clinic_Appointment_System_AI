"""Only the model provider boundary imports the Google SDK (P6-S02-AC2; P6-S02-T02; backend LLD 6.2).

CI runs `lint-imports` on the code as it is. This test runs the same contract from pyproject.toml on a copy
of the package with one more module that imports the SDK, and expects the run to fail and name it.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import clinic

BACKEND = Path(__file__).resolve().parents[2]
RUN = (
    "import sys; from importlinter.cli import lint_imports; "
    "sys.exit(lint_imports(config_filename=sys.argv[1], cache_dir=None, no_logo=True, "
    "limit_to_contracts=('google-sdk',)))"
)


def test_a_module_outside_the_boundary_importing_the_google_sdk_breaks_the_contract(tmp_path: Path) -> None:
    package = tmp_path / "clinic"
    shutil.copytree(Path(clinic.__file__).parent, package, ignore=shutil.ignore_patterns("__pycache__"))
    (package / "knowledge" / "leak.py").write_text("from google import genai\n", encoding="utf-8")

    run = subprocess.run(  # noqa: S603  # fixed argv, no shell
        [sys.executable, "-c", RUN, str(BACKEND / "pyproject.toml")],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert run.returncode == 1, run.stdout[-2000:]
    assert "clinic.knowledge.leak -> google" in run.stdout
    assert "clinic.assistant.infra.vertex -> google" not in run.stdout
