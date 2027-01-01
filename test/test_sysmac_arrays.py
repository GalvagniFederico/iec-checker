"""Optional Sysmac-specific semantic checks on top of ST open arrays."""
import json
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "bin" / "iec_checker"
PROFILE = ROOT / "iec_checker.sysmac.json"


def check(tmp_path, source, config=PROFILE):
    program = tmp_path / "input.st"
    program.write_text(source, encoding="utf-8")
    result = subprocess.run(
        [BINARY, "--config", config, "--non-interactive", "-o", "json", "-q", program],
        cwd=tmp_path, text=True, capture_output=True, check=True)
    warnings = json.loads(result.stdout)
    assert not any(w["id"].endswith("Error") for w in warnings), warnings
    return [w for w in warnings if w["id"] == "SysmacOpenArray"]


def test_sysmac_declarations_are_opt_in(tmp_path):
    source = """
        PROGRAM Main
        VAR_IN_OUT samples : ARRAY[*] OF INT; END_VAR
        samples[0] := 2;
        END_PROGRAM
        FUNCTION_BLOCK CopyData
        VAR_IN_OUT matrix : ARRAY[*, *, *, *] OF INT; END_VAR
        matrix[0, 0, 0, 0] := 1;
        END_FUNCTION_BLOCK
    """
    default = tmp_path / "default.json"
    default.write_text("{}", encoding="utf-8")
    assert not check(tmp_path, source, default)
    warnings = check(tmp_path, source)
    assert len(warnings) == 2, warnings
    assert any("function or function block" in w["msg"] for w in warnings)
    assert any("three array dimensions" in w["msg"] for w in warnings)


def test_whole_array_assignments_exclude_call_arguments(tmp_path):
    warnings = check(tmp_path, """FUNCTION_BLOCK CopyData
        VAR_IN_OUT src, dst : ARRAY[*] OF INT; END_VAR
        VAR fixed : ARRAY[1..3] OF INT; count : UINT; END_VAR
        dst := src;
        fixed := dst;
        src := fixed;
        dst[1] := src[1];
        fixed := fixed;
        CountValues(items := src);
        count := SizeOfAry(In := src);
        count := CountValues(items := src);
        END_FUNCTION_BLOCK
    """)
    assert [w["linenr"] for w in warnings] == [4, 5, 6], warnings
    assert all("whole variable-length array" in w["msg"] for w in warnings)


def test_sizeofary_recognizes_known_elementary_values_only(tmp_path):
    warnings = check(tmp_path, """FUNCTION readSize : UINT
        VAR_IN_OUT src : ARRAY[*, *] OF WORD; END_VAR
        VAR fixed : ARRAY[1..3] OF INT; items : ARRAY[1..3] OF Row; n : INT; END_VAR
        readSize := SizeOfAry(src);
        readSize := SizeOfAry(In := fixed);
        readSize := sizeofary(In := src[1, 2]);
        readSize := SizeOfAry(fixed[n]);
        readSize := SizeOfAry(n);
        readSize := SizeOfAry();
        readSize := SizeOfAry(items[1].values);
        readSize := SizeOfAry(items[1]);
        readSize := SizeOfAry(External.Data);
        readSize := Lib.SizeOfAry(fixed[n]);
        readSize := MAX(SizeOfAry(src[1, 2]), 1);
        END_FUNCTION
    """)
    assert sorted(w["linenr"] for w in warnings) == [6, 7, 8, 9, 14], warnings


def test_user_defined_sizeofary_is_not_the_builtin(tmp_path):
    assert not check(tmp_path, """
        FUNCTION SizeOfAry : UINT
        VAR_INPUT scalarValue : UINT; END_VAR
        SizeOfAry := scalarValue;
        END_FUNCTION
        PROGRAM Main
        VAR n : UINT; END_VAR
        n := SizeOfAry(n);
        END_PROGRAM
    """)


def test_detector_can_be_disabled(tmp_path):
    cfg = tmp_path / "rules.json"
    cfg.write_text(json.dumps({
        "analysis": {"sysmac_arrays": True},
        "detectors": {"disabled": ["SysmacOpenArray"]},
    }), encoding="utf-8")
    assert not check(tmp_path, """
        PROGRAM Main VAR n : UINT; END_VAR
        n := SizeOfAry(n);
        END_PROGRAM
    """, cfg)
