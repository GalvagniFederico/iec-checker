"""Variable-length array parameters in ST, including Sysmac-style FBs."""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "../src"))
from python.core import check_program, filter_warns  # noqa


def parse(source):
    dump = Path("stdin.dump.json")
    try:
        warnings, rc = check_program(source)
        assert rc == 0, warnings
        return json.loads(dump.read_text(encoding="utf-8")), warnings
    finally:
        dump.unlink(missing_ok=True)


def test_open_array_parameter_types():
    scheme, warnings = parse("""
        FUNCTION_BLOCK CopyItems
        VAR_IN_OUT
            src, dst : ARRAY [ * ] OF WORD;
            n : INT;
            grid : array [*, *, *] of Cell;
            fixed : ARRAY[-1..8] OF INT;
        END_VAR
        dst[n] := src[n];
        grid[n, 0, 1].value := fixed[0];
        END_FUNCTION_BLOCK
    """)
    assert not filter_warns(warnings, "OutOfBounds")
    variables = {v["var"]["loc"][1]["name"]: v for v in scheme["function_blocks"][0]["variables"]}
    assert set(variables) == {"SRC", "DST", "N", "GRID", "FIXED"}
    for name in ("SRC", "DST"):
        assert variables[name]["attr"] == ["VarInOut"]
        assert variables[name]["was_init"] is False
        assert variables[name]["ty_spec"] == ["DTyDeclOpenArrayType", 1, ["TyElementary", ["WORD"]]]
    grid = variables["GRID"]["ty_spec"]
    assert grid[:2] == ["DTyDeclOpenArrayType", 3]
    assert grid[2][0] == "TyDerived" and '"CELL"' in json.dumps(grid[2])
    assert variables["FIXED"]["ty_spec"][:2] == [
        "DTyDeclArrayType", [{"arr_lower": -1, "arr_upper": 8}]]


def test_only_known_bounds_are_checked():
    _, warnings = parse("""
        FUNCTION readCell : INT
        VAR_IN_OUT values : ARRAY[*,*] OF INT; END_VAR
        VAR fixed : ARRAY[1..3] OF INT; lo, hi : DINT; END_VAR
        lo := LOWER_BOUND(values, 1);
        hi := UPPER_BOUND(values, 2);
        values[lo, hi] := values[-350, 12345];
        readCell := fixed[4] + values[lo, hi];
        END_FUNCTION
    """)
    assert [w.msg for w in filter_warns(warnings, "OutOfBounds")] == [
        "FIXED index 4 is out of range [1 .. 3]"]


def test_reads_inside_dynamic_subscripts():
    _, warnings = parse("""
        FUNCTION_BLOCK IndexReaders
        VAR_IN_OUT src : ARRAY[*] OF INT; END_VAR
        VAR
            table : ARRAY[0..4] OF INT;
            i, j, lo, offset, unused : INT;
            obj : Cell;
        END_VAR
        src[i] := table[MAX(j, lo)] + src[table[offset + 1]] + src[obj.unused];
        END_FUNCTION_BLOCK
    """)
    assert [w.msg for w in filter_warns(warnings, "UnusedVariable")] == [
        "Found unused local variable: UNUSED"]
    assert not filter_warns(warnings, "OutOfBounds")


def test_open_array_rank_on_read_write_and_nested_call():
    _, warnings = parse("""
        FUNCTION_BLOCK IndexChecks
        VAR_IN_OUT
            samples : ARRAY[*] OF INT;
            matrix : ARRAY[*,*] OF INT;
        END_VAR
        VAR i : INT; END_VAR
        samples[i, 0] := matrix[1, 0];
        i := matrix[i];
        IF i > 0 THEN i := MAX(i, matrix[i, 0, i]); END_IF;
        END_FUNCTION_BLOCK
    """)
    assert sorted(w.msg for w in filter_warns(warnings, "OutOfBounds")) == [
        "MATRIX expects 2 indices, got 1",
        "MATRIX expects 2 indices, got 3",
        "SAMPLES expects 1 index, got 2",
    ]


@pytest.mark.parametrize("declaration", [
    "VAR_IN_OUT items : ARRAY[] OF WORD;",
    "VAR_IN_OUT items : ARRAY[*,] OF WORD;",
    "VAR_IN_OUT items : ARRAY[0..3,*] OF WORD;",
    "VAR_IN_OUT items : ARRAY[*,0..3] OF WORD;",
    "VAR_IN_OUT items : ARRAY[*] OF WORD := [1,2];",
    "VAR items : ARRAY[*] OF WORD;",
    "VAR_INPUT items : ARRAY[*] OF WORD;",
    "VAR_OUTPUT items : ARRAY[*] OF WORD;",
])
def test_reject_invalid_open_array_declarations(declaration):
    try:
        warnings, rc = check_program(
            f"FUNCTION_BLOCK Invalid {declaration} END_VAR items[0] := 0; END_FUNCTION_BLOCK")
        assert rc == 1 and filter_warns(warnings, "ParserError"), warnings
    finally:
        Path("stdin.dump.json").unlink(missing_ok=True)
