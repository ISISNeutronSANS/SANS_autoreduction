import time

from sans_service.config import Settings
from sans_service.db import initialize, database
from sans_service.watcher import Scanner


def test_scanner_registers_only_after_stability(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    sample = data / "SANS2D" / "SANS2D12345.nxs"
    sample.parent.mkdir()
    sample.write_bytes(b"not a real nexus file")
    settings = Settings(data_dir=data, output_dir=tmp_path / "out",
                        database_path=tmp_path / "state.sqlite", file_stability_seconds=0)
    initialize(settings.database_path)
    scanner = Scanner(settings)
    scanner.scan()  # First observation records the signature.
    result = scanner.scan()
    assert result["registered"] == 1
    with database(settings.database_path) as conn:
        row = conn.execute("SELECT instrument, run_number, status FROM runs").fetchone()
    assert tuple(row) == ("SANS2D", "12345", "discovered")


def test_settings_parse_command_as_json_argv():
    settings = Settings(reduction_command='["runner", "--input", "{input}"]')
    assert settings.command_argv() == ["runner", "--input", "{input}"]
