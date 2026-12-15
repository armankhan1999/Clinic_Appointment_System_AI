"""P1-S07-T03 (P1-S07-AC4): every variable the code reads is in a `.env.example`, with a comment and no value.

`scripts/check_env_example.py` at the repository root is the check; CI runs it through this test (the
backend job's pytest step). Fake repositories show each way it fails; the last test runs it on this one.
"""

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[4]
SCRIPT = REPO / "scripts" / "check_env_example.py"

SETTINGS = """
from pydantic import SecretStr
from pydantic_settings import BaseSettings


class FakeSettings(BaseSettings):
    db_password: SecretStr
    api_port: int = 8000
"""
ROOT_EXAMPLE = """# Copy to .env.

# Login password of the runtime role.
DB_PASSWORD=change-me
# Port of the API. Default 8000.
# API_PORT=8000
"""
WEB_EXAMPLE = """# Dashboard.

# Port of the API process.
API_PORT=8000
# Test account.
E2E_PASSWORD=change-me
"""
WEB_CODE = 'export const port = process.env.API_PORT ?? "8000";\n'


def fake_repo(
    tmp_path: Path,
    *,
    root_example: str = ROOT_EXAMPLE,
    settings: str = SETTINGS,
    web_example: str = WEB_EXAMPLE,
    web_code: str = WEB_CODE,
    backend_files: dict[str, str] | None = None,
    web_files: dict[str, str] | None = None,
) -> Path:
    files = {
        ".env.example": root_example,
        "apps/backend/src/fakeapp/__init__.py": "",
        "apps/backend/src/fakeapp/settings.py": settings,
        "apps/web/package.json": "{}\n",
        "apps/web/.env.example": web_example,
        "apps/web/next.config.ts": web_code,
        **(backend_files or {}),
        **(web_files or {}),
    }
    for relative, content in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return tmp_path


def check(root: Path | None = None) -> subprocess.CompletedProcess[str]:
    args = [] if root is None else ["--root", str(root), "--backend-src", str(root / "apps/backend/src")]
    return subprocess.run(  # noqa: S603  # fixed argv, no shell
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, check=False, timeout=120
    )


def assert_fails(result: subprocess.CompletedProcess[str], *expected: str) -> None:
    assert result.returncode == 1, result.stdout + result.stderr
    for text in expected:
        assert text in result.stdout, result.stdout


def test_a_fully_documented_repository_passes(tmp_path: Path) -> None:
    result = check(fake_repo(tmp_path))
    assert (result.returncode, result.stderr) == (0, ""), result.stdout
    assert result.stdout.startswith("OK")


def test_a_setting_missing_from_the_example_fails(tmp_path: Path) -> None:
    example = ROOT_EXAMPLE.replace("# Port of the API. Default 8000.\n# API_PORT=8000\n", "")
    assert_fails(check(fake_repo(tmp_path, root_example=example)), ".env.example", "API_PORT", "FakeSettings")


def test_a_required_setting_must_not_be_commented_out(tmp_path: Path) -> None:
    example = ROOT_EXAMPLE.replace("DB_PASSWORD=change-me", "# DB_PASSWORD=change-me")
    assert_fails(check(fake_repo(tmp_path, root_example=example)), "DB_PASSWORD", "required")


@pytest.mark.parametrize(
    ("where", "line", "name"),
    [
        ("root", "DB_PASSWORD=Xk9-real-looking-value", "DB_PASSWORD"),
        ("root", "# OLD_API_TOKEN=Xk9-real-looking-value", "OLD_API_TOKEN"),
        ("web", "E2E_PASSWORD=Xk9-real-looking-value", "E2E_PASSWORD"),
        ("root", "DB_PASSWORD=change-me,Xk9-real-looking-value", "DB_PASSWORD"),
    ],
)
def test_a_real_looking_secret_value_fails_and_is_never_printed(
    tmp_path: Path, where: str, line: str, name: str
) -> None:
    if where == "root":
        root = ROOT_EXAMPLE.replace("DB_PASSWORD=change-me", "DB_PASSWORD=change-me\n" + line, 1)
        if line.startswith("DB_PASSWORD"):
            root = ROOT_EXAMPLE.replace("DB_PASSWORD=change-me", line)
        repo = fake_repo(tmp_path, root_example=root)
    else:
        repo = fake_repo(tmp_path, web_example=WEB_EXAMPLE.replace("E2E_PASSWORD=change-me", line))
    result = check(repo)
    assert_fails(result, name, "placeholder")
    assert "Xk9" not in result.stdout + result.stderr


@pytest.mark.parametrize("value", ["", "change-me", "replace-with-the-password", "<current>,<previous>"])
def test_placeholders_are_accepted_for_secrets(tmp_path: Path, value: str) -> None:
    example = ROOT_EXAMPLE.replace("DB_PASSWORD=change-me", f"DB_PASSWORD={value}")
    assert check(fake_repo(tmp_path, root_example=example)).returncode == 0


def with_line(line: str) -> str:
    """ROOT_EXAMPLE plus one documented, uncommented line."""
    return ROOT_EXAMPLE + "\n# A variable the code does not read.\n" + line + "\n"


# Built at run time so this file holds no token-shaped literal for a secret scanner to flag. All made up.
FAKE = "Xk9" + "q" * 37
TOKEN_SHAPES = {
    "aws-access-key-id": "AK" + "IA" + "Q" * 16,
    "github-token": "gh" + "p_" + FAKE,
    "slack-token": "xo" + "xb-" + FAKE,
    "live-api-key": "sk" + "_live_" + FAKE,
    "razorpay-key": "rz" + "p_live_" + FAKE,
    "jwt": "ey" + "J" + FAKE + ".ey" + "J" + FAKE + "." + FAKE,
    "private-key": "-----BEGIN " + "PRIVATE KEY-----" + FAKE,
}


@pytest.mark.parametrize(
    "line",
    [
        "SENTRY_DSN=Xk9-real-looking-value",
        "GOOGLE_CREDENTIAL_JSON=Xk9-real-looking-value",
        "PRIVATE_SIGNING_MATERIAL=Xk9-real-looking-value",
        "SMTP_PWD=Xk9-real-looking-value",
        "SERVICE_TOKEN_KEYS=kid1:Xk9-real-looking-value",
        "OLD_SIGNING_KEYS=Xk9-real-looking-value",
    ],
)
def test_more_secret_names_must_hold_placeholders(tmp_path: Path, line: str) -> None:
    result = check(fake_repo(tmp_path, root_example=with_line(line)))
    assert_fails(result, line.split("=", 1)[0], "placeholder")
    assert "Xk9" not in result.stdout + result.stderr


@pytest.mark.parametrize(
    "value",
    [
        "postgresql://app:Xk9-real-password@db.internal:5432/postgres",
        "rediss://:Xk9-real-token@cache.internal:6379",
        "https://user:Xk9-real-password@hooks.example.com/v1",
    ],
)
def test_a_credential_inside_a_url_fails_whatever_the_name(tmp_path: Path, value: str) -> None:
    result = check(fake_repo(tmp_path, root_example=with_line(f"# SERVICE_URL={value}")))
    assert_fails(result, "SERVICE_URL", "credential")
    assert "Xk9" not in result.stdout + result.stderr


@pytest.mark.parametrize("value", TOKEN_SHAPES.values(), ids=TOKEN_SHAPES.keys())
def test_a_known_token_shape_fails_whatever_the_name(tmp_path: Path, value: str) -> None:
    result = check(
        fake_repo(tmp_path, web_example=WEB_EXAMPLE + "# Analytics setting.\nANALYTICS_ID=" + value + "\n")
    )
    assert_fails(result, "ANALYTICS_ID", "credential")
    assert FAKE not in result.stdout + result.stderr
    assert "Q" * 16 not in result.stdout + result.stderr


@pytest.mark.parametrize(
    "line",
    [
        "SERVICE_URL=postgresql://app:<password>@db.internal:5432/postgres",
        "SERVICE_URL=https://api.example.com/v1?mode=1",
        "SERVICE_URL=rediss://<cluster-endpoint>:6379",
        "SENTRY_DSN=",
        "OLD_SIGNING_KEYS=<kid>:<key>,<kid>:<key>",
    ],
)
def test_placeholders_and_plain_urls_pass(tmp_path: Path, line: str) -> None:
    result = check(fake_repo(tmp_path, root_example=with_line(line)))
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize(
    "line", ["export EXTRA_FLAG=1", "EXTRA_FLAG = 1", "# export EXTRA_FLAG=1", "extra_flag=1", "EXTRA-FLAG=1"]
)
def test_a_variable_line_the_check_cannot_read_fails(tmp_path: Path, line: str) -> None:
    result = check(fake_repo(tmp_path, root_example=with_line(line)))
    assert_fails(result, "line 9", "NAME=value")


def test_a_variable_without_a_comment_fails(tmp_path: Path) -> None:
    example = ROOT_EXAMPLE.replace("# Login password of the runtime role.\n", "")
    assert_fails(check(fake_repo(tmp_path, root_example=example)), "DB_PASSWORD", "comment")


def test_a_variable_listed_twice_fails(tmp_path: Path) -> None:
    example = ROOT_EXAMPLE + "\n# Again.\n# API_PORT=8001\n"
    assert_fails(check(fake_repo(tmp_path, root_example=example)), "API_PORT", "twice")


@pytest.mark.parametrize(
    "code", ["process.env.NEW_FLAG === '1'", 'process.env["NEW_FLAG"]', "process.env['NEW_FLAG']"]
)
def test_a_frontend_read_missing_from_its_example_fails(tmp_path: Path, code: str) -> None:
    repo = fake_repo(tmp_path, web_files={"apps/web/lib/flag.ts": f"export const flag = {code};\n"})
    assert_fails(check(repo), "apps/web/lib/flag.ts", "NEW_FLAG")


def test_platform_variables_and_build_output_need_no_entry(tmp_path: Path) -> None:
    repo = fake_repo(
        tmp_path,
        web_files={
            "apps/web/lib/mode.ts": "export const ci = !!process.env.CI && process.env.NODE_ENV === 'dev';\n",
            "apps/web/node_modules/pkg/index.js": "module.exports = process.env.SOMETHING_ELSE;\n",
            "apps/web/.next/server/page.js": "process.env.BUILD_ONLY;\n",
        },
    )
    assert check(repo).returncode == 0


@pytest.mark.parametrize("code", ["process.env[key]", "{ ...process.env }", "const { A } = process.env"])
def test_an_undeclared_dynamic_read_fails(tmp_path: Path, code: str) -> None:
    repo = fake_repo(
        tmp_path, web_files={"apps/web/lib/any.ts": f"const key = 'A';\nexport const x = {code};\n"}
    )
    assert_fails(check(repo), "apps/web/lib/any.ts", "dynamic")


def test_a_frontend_app_that_reads_variables_needs_an_example(tmp_path: Path) -> None:
    repo = fake_repo(tmp_path)
    (repo / "apps/web/.env.example").unlink()
    assert_fails(check(repo), "apps/web/.env.example", "missing")


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ('import os\n\nvalue = os.environ["DIRECT_ONE"]\n', "DIRECT_ONE"),
        ('import os\n\nvalue = os.getenv("DIRECT_TWO", "x")\n', "DIRECT_TWO"),
        ('from os import environ\n\nvalue = environ.get("DIRECT_THREE")\n', "DIRECT_THREE"),
        ("import os\n\nname = 'X'\nvalue = os.environ[name]\n", "dynamic"),
    ],
)
def test_a_direct_backend_environment_read_must_be_listed(tmp_path: Path, code: str, expected: str) -> None:
    repo = fake_repo(tmp_path, backend_files={"apps/backend/src/fakeapp/direct.py": code})
    assert_fails(check(repo), "fakeapp/direct.py", expected)


def test_a_settings_alias_the_checker_cannot_map_is_refused(tmp_path: Path) -> None:
    settings = SETTINGS.replace(
        "from pydantic import SecretStr", "from pydantic import AliasChoices, Field, SecretStr"
    )
    settings += '    extra: str = Field(default="", validation_alias=AliasChoices("EXTRA_A", "EXTRA_B"))\n'
    assert_fails(check(fake_repo(tmp_path, settings=settings)), "FakeSettings", "extra")


def test_this_repository_documents_every_variable() -> None:
    result = check()
    assert (result.returncode, result.stderr) == (0, ""), result.stdout
    assert result.stdout.startswith("OK")
