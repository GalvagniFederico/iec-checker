"""Verify the opt-in Sysmac rule set through the native CLI."""
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "bin" / "iec_checker"
PROFILE = ROOT / "iec_checker.sysmac.json"


def _check(source, config=None):
    args = [BINARY, "--non-interactive", "-o", "json", "-q"]
    if config is not None:
        args.extend(["--config", config])
    result = subprocess.run([*args, source], cwd=source.parent, text=True, capture_output=True)
    return result.returncode, json.loads(result.stdout)


def test_sysmac_profile_only_disables_missing_else(tmp_path):
    source = tmp_path / "conditional.st"
    source.write_text(
        "PROGRAM Controller\n"
        "VAR n : INT; i : INT; END_VAR\n"
        "IF n = 0 THEN n := 1; END_IF;\n"
        "IF n = 1 THEN n := 2; ELSIF n = 2 THEN n := 3; END_IF;\n"
        "IF n = 3 THEN n := 4; ELSE n := 5; END_IF;\n"
        "CASE n OF 0: n := 1; 1: n := 2; END_CASE;\n"
        "FOR i := 1 TO 5 DO i := i + 1; END_FOR;\n"
        "END_PROGRAM\n",
        encoding="utf-8",
    )
    defaults = tmp_path / "defaults.json"
    defaults.write_text("{}", encoding="utf-8")
    rc, baseline = _check(source, defaults)
    assert rc == 0
    assert sorted(w["linenr"] for w in baseline if w["id"] == "PLCOPEN-L17") == [3, 4]
    assert any(w["id"] == "PLCOPEN-L22" for w in baseline)

    rc, sysmac = _check(source, PROFILE)
    assert rc == 0
    assert sysmac == [w for w in baseline if w["id"] != "PLCOPEN-L17"]

    # An explicit config must also override automatic discovery in the working directory.
    (tmp_path / "iec_checker.json").write_bytes(PROFILE.read_bytes())
    assert _check(source) == (0, sysmac)
    assert _check(source, defaults) == (0, baseline)


def test_sysmac_profile_preserves_parser_errors(tmp_path):
    source = tmp_path / "incomplete.st"
    source.write_text("PROGRAM Controller IF TRUE THEN RETURN; END_PROGRAM\n", encoding="utf-8")
    rc, warnings = _check(source, PROFILE)
    assert rc != 0
    assert any(w["id"] == "ParserError" for w in warnings)


def test_sysmac_buffer_and_typed_enum_syntax(tmp_path):
    source = tmp_path / "packet.st"
    source.write_text(
        "FUNCTION_BLOCK PacketExample\n"
        "VAR_IN_OUT buffer : ARRAY[*] OF BYTE; END_VAR\n"
        "VAR payload : DWORD; roundtrip : DWORD; elapsed : TIME; count : UINT; END_VAR\n"
        "IF SizeOfAry(In := buffer) >= 4 THEN\n"
        "    count := ToAryByte(payload, _eBYTE_ORDER#_LOW_HIGH, buffer[0]);\n"
        "    AryByteTo(buffer[0], count, _eBYTE_ORDER#_LOW_HIGH, roundtrip);\n"
        "    elapsed := NanoSecToTime(LINT#1200);\n"
        "END_IF;\n"
        "END_FUNCTION_BLOCK\n", encoding="utf-8")
    rc, warnings = _check(source, PROFILE)
    assert rc == 0, warnings
    assert not any(w["id"] in {"PLCOPEN-L17", "SysmacOpenArray", "OutOfBounds"} for w in warnings)
