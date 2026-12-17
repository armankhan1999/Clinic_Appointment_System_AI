"""A failed test must not print the arguments of the functions it passed through: for a database connection
they hold the password, and CI keeps its output."""

import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]

# The value is put together at run time, so finding it in the output means that pytest printed the argument.
FAILING_TEST = """
def connect(password):
    raise ConnectionError("no answer")


def test_the_database_answers():
    connect("-".join(["value", "of", "the", "password"]))
"""


def test_a_failed_connection_does_not_print_its_password(tmp_path: Path) -> None:
    module = tmp_path / "test_connection.py"
    module.write_text(FAILING_TEST, encoding="utf-8")
    result = subprocess.run(  # noqa: S603  # fixed argv, no shell
        [sys.executable, "-m", "pytest", "-c", str(BACKEND / "pyproject.toml"), "--rootdir", str(tmp_path),
         "-p", "no:cacheprovider", str(module)],
        capture_output=True, text=True, encoding="utf-8", cwd=BACKEND, timeout=120, check=False,
    )  # fmt: skip
    assert "ConnectionError: no answer" in result.stdout, "the cause of the failure stays visible"
    assert "value-of-the-password" not in result.stdout + result.stderr
