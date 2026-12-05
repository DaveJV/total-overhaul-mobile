from cli import main

def test_cli_help(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["cli"])
    assert main() == 0
    assert "Total Overhaul Mobile" in capsys.readouterr().out