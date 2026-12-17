"""scripts/db_role_passwords.py prints each role's password as a SCRAM verifier (P2-S04-T04; data LLD 2.3).

Every run here reads a temporary env file with made-up values; the repository's own .env is never opened.
"""

import base64
import hashlib
import hmac
import importlib.util
import re
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[4]
PHASE1 = {
    "DB_MIGRATOR_PASSWORD": "m" * 43,
    "DB_APP_PASSWORD": "a" * 43,
    "DB_TEST_APP_PASSWORD": "t" * 43,
}
STATEMENT = re.compile(
    r"alter role (?P<role>clinic_[a-z_]+) with password "
    r"'SCRAM-SHA-256\$(?P<iterations>\d+):(?P<salt>[^$]+)\$(?P<stored>[^:]+):(?P<server>[^']+)';"
)


@pytest.fixture(scope="module")
def script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "db_role_passwords", REPO / "scripts" / "db_role_passwords.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def env_file(tmp_path: Path, **values: str) -> Path:
    path = tmp_path / ".env"
    lines = ["# made-up values", "", *(f"{name}={value}" for name, value in values.items())]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def created_roles(file_name: str) -> set[str]:
    """The roles a bootstrap file creates: the array its `create role` loop walks."""
    sql = (REPO / "infrastructure" / "db" / file_name).read_text(encoding="utf-8")
    [array] = re.findall(r"foreach r in array array\[(.*?)\] loop\s+if not exists", sql, re.DOTALL)
    return set(re.findall(r"'(\w+)'", array))


def test_every_role_the_bootstrap_files_create_has_a_password_variable(script: ModuleType) -> None:
    assert set(script.ROLES) == created_roles("bootstrap.sql") | created_roles("bootstrap_phase2.sql")
    assert len(set(script.ROLES.values())) == len(script.ROLES), "two roles would share one password"
    for role, variable in script.ROLES.items():
        assert variable == f"DB_{role.removeprefix('clinic_').upper()}_PASSWORD"


def test_each_role_with_a_password_gets_a_verifier_of_it(
    script: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    values = {**PHASE1, "DB_GATEWAY_PASSWORD": "g" * 43, "DB_TEST_MAINTENANCE_PASSWORD": "n" * 43}
    assert script.main(env_file(tmp_path, **values)) == 0
    output = capsys.readouterr()
    statements = {
        match["role"]: match for match in map(STATEMENT.fullmatch, output.out.splitlines()) if match
    }
    assert len(statements) == len(output.out.splitlines())
    assert {script.ROLES[role]: role for role in statements}.keys() == values.keys()
    for role, match in statements.items():
        password = values[script.ROLES[role]].encode()
        salt, iterations = base64.b64decode(match["salt"]), int(match["iterations"])
        salted = hashlib.pbkdf2_hmac("sha256", password, salt, iterations)
        client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
        assert base64.b64decode(match["stored"]) == hashlib.sha256(client_key).digest(), role
        server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
        assert base64.b64decode(match["server"]) == server_key, role
    assert not any(value in output.out + output.err for value in values.values())


def test_a_phase_2_role_without_a_password_is_named_and_left_alone(
    script: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """It cannot log in yet, which is right until a process needs it; the operator must still see it."""
    assert script.main(env_file(tmp_path, **PHASE1, DB_MAINTENANCE_PASSWORD="")) == 0
    output = capsys.readouterr()
    assert [line.split()[2] for line in output.out.splitlines()] == [
        "clinic_migrator", "clinic_app", "clinic_test_app",
    ]  # fmt: skip
    skipped = set(script.ROLES.values()) - set(PHASE1)
    assert {line.split()[1] for line in output.err.splitlines()} == skipped


@pytest.mark.parametrize("variable", ["DB_APP_PASSWORD", "DB_GATEWAY_PASSWORD"])
@pytest.mark.parametrize("value", ["change-me", "x" * 31, "x" * 43 + "'", "x" * 20 + " " + "x" * 20])
def test_a_password_that_was_not_generated_is_refused_before_anything_is_printed(
    script: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], variable: str, value: str
) -> None:
    assert script.main(env_file(tmp_path, **{**PHASE1, variable: value})) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert variable in output.err
    assert value not in output.err


@pytest.mark.parametrize("variable", PHASE1)
def test_a_missing_phase_1_password_is_refused(
    script: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str], variable: str
) -> None:
    values = {name: value for name, value in PHASE1.items() if name != variable}
    assert script.main(env_file(tmp_path, **values)) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert variable in output.err


def test_one_password_for_two_roles_is_refused(
    script: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Separate roles exist so that one leaked password opens one role only (data LLD 2.3)."""
    values = {**PHASE1, "DB_GATEWAY_PASSWORD": PHASE1["DB_APP_PASSWORD"]}
    assert script.main(env_file(tmp_path, **values)) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "DB_APP_PASSWORD" in output.err
    assert "DB_GATEWAY_PASSWORD" in output.err
    assert "a" * 43 not in output.err
