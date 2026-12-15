"""The `aws login` credential path: `--profile` plumbing and the CRT-missing advisory (issue #1).

None of this reaches AWS. `main()` is replaced with a stub that raises the exception botocore
would, so the tests pin what `cli()` does with it: the exit code, and that the message names the
profile in play and the HTTPS mirror where one exists.
"""

import sys

import botocore.compat
import pytest
from botocore.exceptions import LoginTokenLoadError, MissingDependencyException

import warc2zip
from warc2zip import cli, format_login_provider_error, login_profile_without_crt

CC_INPUT = "s3://commoncrawl/crawl-data/CC-MAIN-2026-21/segments/1/warc/x.warc.gz"
LOGIN_ERROR = MissingDependencyException(
    msg='Using the login credential provider requires an additional dependency. You will need to pip install "botocore[crt]"'
)


LOGIN_PROFILE = "login_session = arn:aws:iam::123456789012:user/someone\n"


@pytest.fixture(autouse=True)
def aws_config(monkeypatch, tmp_path):
    """Point botocore at empty config files and clear AWS env vars; returns a writer for the config."""
    config, credentials = tmp_path / "config", tmp_path / "credentials"
    config.write_text("")
    credentials.write_text("")
    for var in (
        "AWS_PROFILE",
        "AWS_DEFAULT_PROFILE",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_WEB_IDENTITY_TOKEN_FILE",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", str(config))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(credentials))

    def write(config_text, credentials_text=""):
        config.write_text(config_text)
        credentials.write_text(credentials_text)

    return write


@pytest.fixture
def no_crt(monkeypatch):
    """awscrt unavailable, as on Windows ARM64: botocore's login provider checks compat.EC."""
    monkeypatch.setattr(botocore.compat, "EC", None)


def raising_main(error):
    def fake_main(*args, **kwargs):
        raise error

    return fake_main


def test_cli_explains_a_login_profile_without_crt(monkeypatch, capsys):
    monkeypatch.setattr(warc2zip, "main", raising_main(LOGIN_ERROR))
    monkeypatch.setattr(sys, "argv", ["warc2zip", CC_INPUT, "--profile", "cc-login"])
    with pytest.raises(SystemExit) as exc:
        cli()
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "profile 'cc-login' uses the `aws login` credential provider" in err
    assert "botocore[crt]" in err
    assert "https://data.commoncrawl.org/crawl-data/CC-MAIN-2026-21/segments/1/warc/x.warc.gz" in err
    assert "Underlying error: Missing Dependency: Using the login" in err


def test_cli_reports_an_expired_login_session(monkeypatch, capsys):
    error = LoginTokenLoadError(error_msg="Token has expired, run `aws login` again")
    monkeypatch.setattr(warc2zip, "main", raising_main(error))
    monkeypatch.setattr(sys, "argv", ["warc2zip", CC_INPUT])
    with pytest.raises(SystemExit) as exc:
        cli()
    assert exc.value.code == 1
    assert "Error: Error loading login session token: Token has expired" in capsys.readouterr().err


def test_profile_is_passed_to_main_for_s3_only(monkeypatch, capsys):
    seen = {}

    def fake_main(input_file, output_path=None, **kwargs):
        seen.update(kwargs, input_file=input_file)
        return 0

    monkeypatch.setattr(warc2zip, "main", fake_main)
    monkeypatch.setattr(sys, "argv", ["warc2zip", CC_INPUT, "--profile", "cc"])
    assert cli() == 0
    assert seen["input_file"] == CC_INPUT and seen["profile"] == "cc"

    monkeypatch.setattr(sys, "argv", ["warc2zip", "local.warc.gz", "--profile", "cc"])
    with pytest.raises(SystemExit) as exc:
        cli()
    assert exc.value.code == 2  # argparse usage error
    assert "--profile is only valid for s3:// inputs" in capsys.readouterr().err


def test_message_names_the_profile_from_env_or_default(monkeypatch):
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    assert "profile 'default'" in format_login_provider_error(CC_INPUT, None, LOGIN_ERROR)
    monkeypatch.setenv("AWS_PROFILE", "from-env")
    assert "profile 'from-env'" in format_login_provider_error(CC_INPUT, None, LOGIN_ERROR)
    assert "profile 'explicit'" in format_login_provider_error(CC_INPUT, "explicit", LOGIN_ERROR)


def test_https_mirror_is_only_suggested_for_commoncrawl():
    other_bucket = format_login_provider_error("s3://my-bucket/x.warc.gz", None, LOGIN_ERROR)
    assert "data.commoncrawl.org" not in other_bucket
    assert "Alternatively" in other_bucket  # switching credential source still helps


def test_non_login_missing_dependency_gets_the_generic_message():
    error = MissingDependencyException(msg="Using S3 Express requires an additional dependency")
    message = format_login_provider_error(CC_INPUT, "cc", error)
    assert message.startswith("Error: this AWS operation requires awscrt.")
    assert "aws login" not in message and "Alternatively" not in message
    assert "botocore[crt]" in message


def test_windows_arm64_message_explains_the_missing_wheel(monkeypatch):
    monkeypatch.setattr(warc2zip, "is_windows_arm64", lambda: True)
    message = format_login_provider_error(CC_INPUT, "cc", LOGIN_ERROR)
    assert "no prebuilt wheel" in message
    assert "should already be present" not in message
    assert "Alternatively" in message  # other credential sources still listed


def test_precheck_stops_a_login_profile_before_any_output(monkeypatch, capsys, aws_config, no_crt):
    aws_config("[profile cc-login]\n" + LOGIN_PROFILE)
    monkeypatch.setattr(warc2zip, "main", raising_main(AssertionError("main() must not run")))
    monkeypatch.setattr(sys, "argv", ["warc2zip", CC_INPUT, "--profile", "cc-login"])
    assert cli() == 1
    err = capsys.readouterr().err
    assert err.startswith("Error: AWS profile 'cc-login' uses the `aws login` credential provider")
    assert "botocore[crt]" in err and "data.commoncrawl.org" in err
    assert "Underlying error" not in err  # nothing failed yet: the check ran first


def test_precheck_follows_aws_profile_and_default(monkeypatch, aws_config, no_crt):
    aws_config("[default]\n" + LOGIN_PROFILE + "[profile other]\n" + LOGIN_PROFILE)
    assert login_profile_without_crt(CC_INPUT, None) == "default"
    monkeypatch.setenv("AWS_PROFILE", "other")
    assert login_profile_without_crt(CC_INPUT, None) == "other"


def test_precheck_passes_when_crt_is_installed(monkeypatch, aws_config):
    aws_config("[default]\n" + LOGIN_PROFILE)
    monkeypatch.setattr(botocore.compat, "EC", object())
    assert login_profile_without_crt(CC_INPUT, None) is None


@pytest.mark.parametrize(
    "config, credentials",
    [
        ("[default]\nregion = us-east-1\n", ""),  # not an `aws login` profile
        ("[default]\n" + LOGIN_PROFILE + "sso_session = corp\n", ""),  # SSO is tried first
        ("[default]\n" + LOGIN_PROFILE, "[default]\naws_access_key_id = A\naws_secret_access_key = B\n"),
    ],
)
def test_precheck_ignores_profiles_that_never_reach_login(aws_config, no_crt, config, credentials):
    aws_config(config, credentials)
    assert login_profile_without_crt(CC_INPUT, None) is None


def test_precheck_ignores_non_s3_and_unknown_profiles(aws_config, no_crt):
    aws_config("[default]\n" + LOGIN_PROFILE)
    assert login_profile_without_crt("https://data.commoncrawl.org/x.warc.gz", None) is None
    assert login_profile_without_crt(CC_INPUT, "missing") is None  # botocore reports it during the run


def test_environment_keys_win_unless_profile_is_explicit(monkeypatch, aws_config, no_crt):
    aws_config("[default]\n" + LOGIN_PROFILE + "[profile cc-login]\n" + LOGIN_PROFILE)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "A")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "B")
    assert login_profile_without_crt(CC_INPUT, None) is None
    # an explicit profile makes botocore drop the environment provider
    assert login_profile_without_crt(CC_INPUT, "cc-login") == "cc-login"
