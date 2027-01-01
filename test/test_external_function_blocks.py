"""Function blocks whose declarations are supplied by an external library."""
import json
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "bin" / "iec_checker"
PROFILE = ROOT / "iec_checker.sysmac.json"


def _warnings(source, config):
    p = subprocess.run(
        [BINARY, "--config", config, "--non-interactive", "-o", "json", "-q", source],
        cwd=source.parent, text=True, capture_output=True, check=True,
    )
    warnings = json.loads(p.stdout)
    return {
        rule: sorted(w["linenr"] for w in warnings if w["id"] == rule)
        for rule in ("PLCOPEN-CP3", "UncalledInstance")
    }


def test_sysmac_instance_classification(tmp_path):
    source = tmp_path / "blocks.st"
    source.write_text(
        "PROGRAM Controller\n"
        "VAR\n"
        "  powered : mc_power;\n"
        "  stopping : MC_Stop;\n"
        "  reading : EC_CoESDORead;\n"
        "  custom : MC_PowerData;\n"
        "  timer : TON;\n"
        "  ok : BOOL := FALSE;\n"
        "END_VAR\n"
        "powered(Enable := TRUE);\n"
        "ok := powered.Status AND stopping.Done;\n"
        "ok := reading.Done AND custom.Valid AND timer.Q;\n"
        "END_PROGRAM\n",
        encoding="utf-8",
    )
    default = tmp_path / "default.json"
    default.write_text("{}", encoding="utf-8")
    assert _warnings(source, default) == {
        "PLCOPEN-CP3": [3, 4, 5, 6], "UncalledInstance": [7],
    }
    assert _warnings(source, PROFILE) == {
        "PLCOPEN-CP3": [6], "UncalledInstance": [4, 5, 7],
    }


def test_explicit_qualified_types_and_roundtrip(tmp_path):
    source = tmp_path / "qualified.st"
    source.write_text(
        "PROGRAM Controller\n"
        "VAR\n"
        "  a : LibraryA.Drive;\n"
        "  b : LibraryB.Drive;\n"
        "  c : Drive;\n"
        "  ok : BOOL := FALSE;\n"
        "END_VAR\n"
        "ok := a.Ready AND b.Ready AND c.Ready;\n"
        "END_PROGRAM\n",
        encoding="utf-8",
    )
    config = tmp_path / "custom.json"
    names = ["librarya.DRIVE"]
    data = {"analysis": {"external_function_blocks": names}}
    config.write_text(json.dumps(data), encoding="utf-8")
    dump = subprocess.check_output([BINARY, "--config", config, "--dump-config"], text=True)
    assert json.loads(dump)["analysis"]["external_function_blocks"] == names
    config.write_text(dump, encoding="utf-8")
    assert _warnings(source, config) == {"PLCOPEN-CP3": [4, 5], "UncalledInstance": [3]}


@pytest.mark.parametrize("names", [["MC_*"], ["Library..Drive"], [1], "MC_Power"])
def test_invalid_type_names_rejected(tmp_path, names):
    config = tmp_path / "invalid.json"
    data = {"analysis": {"external_function_blocks": names}}
    config.write_text(json.dumps(data), encoding="utf-8")
    p = subprocess.run([BINARY, "--config", config, "--dump-config"],
                       text=True, capture_output=True)
    assert p.returncode != 0
    assert "external_function_blocks" in p.stderr
