from typer.testing import CliRunner

from tlmc.cli import app


def test_account_cli_help_exposes_all_management_subcommands():
    runner = CliRunner()
    res = runner.invoke(app, ["account", "--help"])
    assert res.exit_code == 0
    for cmd in (
        "login",
        "import-ambient",
        "export-bundle",
        "import-bundle",
        "list",
        "show",
        "refresh",
        "enable",
        "disable",
        "set-limits",
        "remove",
    ):
        assert cmd in res.stdout

    t_res = runner.invoke(app, ["task", "--help"])
    assert t_res.exit_code == 0
    assert "rebind-account" in t_res.stdout
