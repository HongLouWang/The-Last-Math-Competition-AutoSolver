from typer.testing import CliRunner

from tlmc.cli import app


def test_account_cli_help_exposes_all_management_subcommands():
    runner = CliRunner()
    res = runner.invoke(app, ["account", "--help"])
    assert res.exit_code == 0
    for cmd in (
        "login",
        "add",
        "edit",
        "test",
        "import-ambient",
        "list",
        "show",
        "refresh",
        "enable",
        "disable",
        "remove",
    ):
        assert cmd in res.stdout

    t_res = runner.invoke(app, ["task", "--help"])
    assert t_res.exit_code == 0
    assert "pin" in t_res.stdout
    assert "unpin" in t_res.stdout

    for grp in ("provider", "profile", "role", "github", "routing"):
        g_res = runner.invoke(app, [grp, "--help"])
        assert g_res.exit_code == 0
