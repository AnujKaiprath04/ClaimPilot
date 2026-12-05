import json
from pathlib import Path

from typer.testing import CliRunner

from claimgen.cli import app


def test_cli_generate_and_summary(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["generate", "--n", "12", "--out", str(tmp_path), "--no-render"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["n_claims"] == 12
    summary = runner.invoke(app, ["summary", str(tmp_path)])
    assert summary.exit_code == 0
    assert '"n_claims": 12' in summary.output
