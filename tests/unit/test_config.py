from pathlib import Path

import pytest

from ems.config import ConfigError, load_station_config
from ems.main import app_from_env

REPO_ROOT = Path(__file__).parents[2]


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "station.yaml"
    path.write_text(text, encoding="utf-8")
    return path


VALID = """
grid_capacity_kw: 150
chargers:
  - id: CP-1
    max_power_kw: 50
    min_power_kw: 6
    connectors: 2
"""


def test_loads_a_valid_config(tmp_path):
    config = load_station_config(write(tmp_path, VALID))

    assert config.grid_capacity_kw == 150
    [charger] = config.chargers
    assert (charger.id, charger.max_power_kw, charger.min_power_kw, charger.connectors) == (
        "CP-1",
        50,
        6,
        2,
    )


def test_min_power_defaults_to_zero(tmp_path):
    config = load_station_config(write(tmp_path, VALID.replace("    min_power_kw: 6\n", "")))

    assert config.chargers[0].min_power_kw == 0


def test_shipped_config_is_the_briefs_example_station():
    config = load_station_config(REPO_ROOT / "config" / "station.yaml")

    assert config.grid_capacity_kw == 400
    assert [
        (charger.id, charger.max_power_kw, charger.connectors) for charger in config.chargers
    ] == [
        ("CP-1", 300, 2),
        ("CP-2", 300, 2),
    ]


@pytest.mark.parametrize("path", sorted((REPO_ROOT / "config" / "examples").glob("*.yaml")))
def test_example_configs_are_valid(path):
    load_station_config(path)


def test_mixed_example_is_the_station_the_tests_use(mixed_station_config):
    path = REPO_ROOT / "config" / "examples" / "mixed-ac-dc.yaml"

    assert load_station_config(path) == mixed_station_config


@pytest.mark.parametrize(
    ("change", "expected_message"),
    [
        (
            ("grid_capacity_kw: 150", "grid_capacity_kw: 0"),
            "grid_capacity_kw: Input should be greater than 0",
        ),
        (
            ("max_power_kw: 50", "max_power_kw: -1"),
            "chargers[0].max_power_kw: Input should be greater than 0",
        ),
        (
            ("connectors: 2", "connectors: 0"),
            "chargers[0].connectors: Input should be greater than or equal to 1",
        ),
        (
            ("min_power_kw: 6", "min_power_kw: 60"),
            "min_power_kw (60.0) is above max_power_kw (50.0)",
        ),
        (("id: CP-1", "id: CP 1/a"), "chargers[0].id: String should match pattern"),
        (
            ("connectors: 2", "connectors: 2\n    conectors: 3"),
            "chargers[0].conectors: Extra inputs are not permitted",
        ),
        (("grid_capacity_kw: 150\n", ""), "grid_capacity_kw: Field required"),
        (("max_power_kw: 50", "max_power_kw: .inf"), "chargers[0].max_power_kw: Input should be"),
    ],
)
def test_invalid_config_names_the_field_and_problem(tmp_path, change, expected_message):
    path = write(tmp_path, VALID.replace(*change))

    with pytest.raises(ConfigError, match="is invalid") as error:
        load_station_config(path)

    assert expected_message in str(error.value)
    assert str(path) in str(error.value)


def test_duplicate_charger_ids_are_rejected(tmp_path):
    second = "  - id: CP-1\n    max_power_kw: 50\n    connectors: 1\n"

    with pytest.raises(ConfigError, match="duplicate charger ids: CP-1"):
        load_station_config(write(tmp_path, VALID + second))


def test_station_without_chargers_is_rejected(tmp_path):
    with pytest.raises(ConfigError, match="chargers: List should have at least 1 item"):
        load_station_config(write(tmp_path, "grid_capacity_kw: 100\nchargers: []\n"))


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="not found.*EMS_CONFIG"):
        load_station_config(tmp_path / "nope.yaml")


def test_malformed_yaml(tmp_path):
    with pytest.raises(ConfigError, match="not valid YAML"):
        load_station_config(write(tmp_path, "chargers: [unclosed"))


def test_empty_file(tmp_path):
    with pytest.raises(ConfigError, match="must be a YAML mapping"):
        load_station_config(write(tmp_path, ""))


def test_app_refuses_to_start_on_invalid_config(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EMS_CONFIG", str(write(tmp_path, "grid_capacity_kw: -5\n")))

    with pytest.raises(SystemExit) as exit_info:
        app_from_env()

    assert exit_info.value.code == 1
    assert "grid_capacity_kw: Input should be greater than 0" in capsys.readouterr().err


def test_app_starts_with_config_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("EMS_CONFIG", str(write(tmp_path, VALID)))

    app = app_from_env()

    assert app.state.station_config.grid_capacity_kw == 150
