"""Native scalar flow, profile selection, and PLC scan boundary regressions."""
import json
from pathlib import Path
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
RULES = ("DeadStore", "ReadBeforeWrite")
PROFILE = ROOT / "iec_checker.sysmac.json"
DEFAULT = "VAR x, y, i : INT; gate : BOOL := TRUE; END_VAR"


def analyze(tmp_path, body, decl=DEFAULT, kind="FUNCTION_BLOCK", config=PROFILE):
    src = tmp_path / "flow.st"
    suffix = " : INT" if kind == "FUNCTION" else ""
    src.write_text(f"{kind} Demo{suffix}\n{decl}\n{body}\nEND_{kind}\n", encoding="utf-8")
    if isinstance(config, dict):
        policy = tmp_path / "policy.json"
        policy.write_text(json.dumps(config), encoding="utf-8")
        config = policy
    args = [ROOT / "bin/iec_checker", "--config", config, "--non-interactive", "-q", "-o", "json"]
    result = subprocess.run([*args, src], cwd=tmp_path, text=True, capture_output=True)
    assert result.returncode == 0, (result.stderr, result.stdout)
    return [(w["id"], w["linenr"], json.loads(w["context"])) for w in json.loads(result.stdout)
            if w["id"] in RULES]


def test_two_writes_in_one_arm(tmp_path):
    rows = analyze(tmp_path, "CASE i OF\n  1: x := 10;\n     X := 20;\nEND_CASE;")
    assert rows == [("DeadStore", 4, {
        "variable": "x", "storage": "cyclic", "overwrite_lines": [5]})]


def test_every_arm(tmp_path):
    rows = analyze(tmp_path, "x := 0;\nIF gate THEN x := 1;\nELSIF i=1 THEN x := 2;\n"
                             "ELSE x := 3;\nEND_IF; y := x;")
    assert len(rows) == 1
    assert rows[0][:2] == ("DeadStore", 3)
    assert rows[0][2]["overwrite_lines"] == [4, 5, 6]


@pytest.mark.parametrize("body", [
    "x := 1; IF gate THEN x := 2; END_IF;",
    "x := 1; CASE i OF 1: x := 2; END_CASE;",
    "x := 1; IF gate THEN RETURN; END_IF; x := 2;",
    "x := 1; IF gate THEN y := x; END_IF; x := 2;",
    "x := 1; x := x + 1;",
    "x := 1; WHILE gate DO y := x; END_WHILE; x := 2;",
    "x := 1; IF FALSE THEN x := 2; END_IF;",
    "x := 1; DoWork(x); x := 2;",
    "y := x; x := 7;",
    "IF gate THEN x := 1; ELSE x := 2; END_IF; y := x;",
    "x := 1; RETURN; y := 0; y := 1;",
    "REPEAT x := 1; UNTIL gate END_REPEAT; y := x;",
    "FOR i := 1 TO 3 DO x := 1; END_FOR; y := x;",
    "FOR i := 3 TO 1 BY -1 DO x := 1; END_FOR; y := x;",
    "FOR i := 2 TO 1 DO x := 1; x := 2; END_FOR;",
    "IF gate THEN RETURN; ELSE x := 1; END_IF; y := x;",
])
def test_valid_paths(tmp_path, body):
    assert not analyze(tmp_path, body)


@pytest.mark.parametrize("body", [
    "IF gate THEN x := 1; END_IF;",
    "CASE i OF 1: x := 1; 2: x := 2; END_CASE;",
    "WHILE gate DO x := 1; EXIT; END_WHILE;",
    "REPEAT IF gate THEN EXIT; END_IF; x := 1; UNTIL gate END_REPEAT;",
    "REPEAT IF gate THEN CONTINUE; END_IF; x := 1; UNTIL gate END_REPEAT;",
    "FOR i := 1 TO y DO x := 1; END_FOR;",
])
def test_cyclic_missing_write(tmp_path, body):
    rows = analyze(tmp_path, body + "\ny := x;")
    assert len(rows) == 1
    assert rows[0][:2] == ("ReadBeforeWrite", 4)
    assert rows[0][2]["storage"] == "cyclic"
    assert rows[0][2]["branch_line"] == 3


def test_call_bindings_and_subscripts(tmp_path):
    decl = DEFAULT + " VAR a : ARRAY[0..4] OF INT; END_VAR"
    assert not analyze(tmp_path, "x := 1; Work(Q => x, In := x); y := x;", decl)
    assert not analyze(tmp_path, "i := 1; a[i] := 2; i := 3;", decl)
    assert not analyze(tmp_path, "i := 1; Work(Q => a[i]); i := 3;", decl)
    rows = analyze(tmp_path, "x := 1; Work(x := y); x := 2;", decl)
    assert [r[:2] for r in rows] == [("DeadStore", 3)]
    rows = analyze(tmp_path, "x := 1;\nWork(Q => x);", decl)
    assert rows[0][2]["overwrite_lines"] == [4]
    rows = analyze(tmp_path, "Work(Q => x, In := x); y := x;", decl, "FUNCTION")
    assert [r[:2] for r in rows] == [("ReadBeforeWrite", 3)]
    assert not analyze(tmp_path, "Work(Q => x); y := x;", decl, "FUNCTION")


def test_storage_and_initializers(tmp_path):
    decl = ("VAR_TEMP x : INT; END_VAR VAR y : INT := 3; END_VAR "
            "VAR_INPUT source : INT; END_VAR VAR_OUTPUT dest : INT; END_VAR")
    rows = analyze(tmp_path, "dest := x + y + source;", decl)
    assert rows == [("ReadBeforeWrite", 3, {"variable": "x", "storage": "automatic"})]
    rows = analyze(tmp_path, "Demo := x;", kind="FUNCTION")
    assert rows[0][0] == "ReadBeforeWrite" and rows[0][2]["variable"] == "x"
    assert not analyze(tmp_path, "x := x + 1;", kind="PROGRAM")
    assert not analyze(tmp_path, "x := x + 1;", kind="FUNCTION_BLOCK")
    assert not analyze(tmp_path, "Demo := x;", "VAR x : INT := 1; END_VAR", "FUNCTION")
    assert not analyze(tmp_path, "y := x; x := 1; x := 2;",
                       "VAR RETAIN x : INT; END_VAR VAR y : INT; END_VAR")
    assert not analyze(tmp_path, "x := 1; x := 2;", "VAR x AT %MW1 : INT; END_VAR")
    assert not analyze(tmp_path, "x := 1; x := 2;", "VAR_IN_OUT x : INT; END_VAR")
    assert not analyze(tmp_path, "x := 1; x := 2;", "VAR_EXTERNAL x : INT; END_VAR")
    assert not analyze(tmp_path, "x := 1; p := REF(x); x := 2;",
                       "VAR x : INT; p : REF_TO INT; END_VAR")


def test_selection(tmp_path):
    body = "IF gate THEN x := 1; END_IF; y := x; y := 3;"
    assert not analyze(tmp_path, body, config={})
    assert sorted(r[0] for r in analyze(tmp_path, body)) == sorted(RULES)
    for rule in RULES:
        enabled = {"detectors": {"enabled": [rule]}}
        assert [r[0] for r in analyze(tmp_path, body, config=enabled)] == [rule]
        disabled = {"analysis": {"local_dataflow": True}, "detectors": {"disabled": [rule]}}
        assert [r[0] for r in analyze(tmp_path, body, config=disabled)] == [
            key for key in RULES if key != rule]


def test_branch_evidence(tmp_path):
    rows = analyze(tmp_path, "IF gate THEN\n x := 1;\nEND_IF;\n"
                             "IF i = 3 THEN y := 2; END_IF;\ny := x;")
    read, = [r for r in rows if r[0] == "ReadBeforeWrite"]
    assert read == ("ReadBeforeWrite", 7, {
        "variable": "x", "storage": "cyclic", "write_line": 4,
        "branch_line": 3, "branch_kind": "if", "branch_edge": "false"})
    read, = analyze(tmp_path, "CASE i OF 0: x := 1; 1: x := 2; END_CASE; y := x;")
    assert read[2]["branch_edge"] == "default"
    assert read[2]["branch_kind"] == "case"


def test_optional_output_and_partial_write(tmp_path):
    assert not analyze(tmp_path, "x := 1; Work(EN := gate, Q => x); y := x;")
    assert not analyze(tmp_path, "x := 1; Work(EN := FALSE, Q => x); y := x;")
    row, = analyze(tmp_path, "x := 1; Work(EN := TRUE, Q => x); y := x;")
    assert row[0] == "DeadStore"
    assert not analyze(tmp_path, "x := 1; x.0 := TRUE; x := 2;")


def test_temp_index_and_function_early_return(tmp_path):
    decl = "VAR_TEMP i : INT; END_VAR VAR a : ARRAY[0..3] OF INT; END_VAR"
    row, = analyze(tmp_path, "a[i] := 2;", decl)
    assert row[:2] == ("ReadBeforeWrite", 3)
    assert row[2]["variable"] == "i"
    assert not analyze(tmp_path, "IF gate THEN RETURN; END_IF; x := 1; Demo := x;",
                       kind="FUNCTION")


def test_guarded_consumption(tmp_path):
    decl = DEFAULT + " VAR valid : BOOL; END_VAR"
    setup = "valid := FALSE; IF gate THEN x := 7; valid := TRUE; END_IF; "
    use = "IF valid THEN y := x; END_IF;"
    assert not analyze(tmp_path, setup + use, decl)
    assert not analyze(tmp_path, "IF gate THEN x := 1; END_IF; IF gate THEN y := x; END_IF;")
    assert not analyze(tmp_path, "IF NOT gate THEN RETURN; END_IF; x := 2; y := x;")
    for middle in ["valid := TRUE;", "valid := i > 0;", "SetFlag(valid);",
                   "IF i = 3 THEN valid := TRUE; END_IF;"]:
        rows = analyze(tmp_path, setup + middle + use, decl)
        assert any(r[0] == "ReadBeforeWrite" and r[2]["variable"] == "x" for r in rows)


def test_flag_join_preserves_possible_missing_write(tmp_path):
    body = ("IF gate THEN x := 1; ELSE gate := TRUE; END_IF; "
            "IF gate THEN y := x; END_IF;")
    row, = analyze(tmp_path, body)
    assert row[0] == "ReadBeforeWrite"
