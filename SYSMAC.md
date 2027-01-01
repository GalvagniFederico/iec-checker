# Sysmac support

The fork is an independent static analysis tool. It reads Structured Text locally. It does not load vendor software, connect to a controller or check the wiring of Ladder diagrams. The examples and tests use synthetic code.

## Build and test

Use an OCaml 5.1+ switch with opam, make, Python, pytest and ijson. Run the following from the root of this checkout. See [dune-project](dune-project) for the dependencies, including the pinned Menhir version.

```sh
opam install . --deps-only -y
eval "$(opam env)"
make build
(cd test && python3 -m pytest -q)
bin/iec_checker --version
bin/iec_checker --config iec_checker.sysmac.json --dump-config
```

## Native array parameters

```iecst
FUNCTION_BLOCK ReadSample
VAR_IN_OUT
    data : ARRAY[*] OF WORD;
    grid : ARRAY[*,*] OF INT;
END_VAR
VAR_INPUT
    row, col : DINT;
END_VAR
VAR_OUTPUT
    count : UINT;
    value : INT;
END_VAR
count := SizeOfAry(In := data);
value := grid[row, col];
END_FUNCTION_BLOCK
```

Save the snippet as `sample.st`. Run `bin/iec_checker --config iec_checker.sysmac.json --non-interactive -o json -i st sample.st`. The sample illustrates syntax. The caller must supply valid indexes for the actual array.

- The parser represents open arrays with `DTyDeclOpenArrayType`. It retains the number of dimensions and the element type. Fixed arrays keep their existing representation. Open dimensions must all be asterisks, without initializers, in `VAR_IN_OUT`.
- `UseDefine` checks the number of indices when subscripting an open array. It continues to check constant indices against known fixed bounds. An open parameter carries no static lower or upper bounds. Passing a whole array into a call is allowed. Names read only through index expressions count as uses.
- The optional `SysmacOpenArray` detector requires `analysis.sysmac_arrays`. It flags open arrays outside functions or function blocks, more than three open dimensions, whole-array assignments involving open parameters, and missing or known scalar inputs to `SizeOfAry`. It accepts both positional and named inputs. Unknown imported types and unresolved fields are left unresolved.
- `analysis.external_function_blocks` lists exact type names, matched without regard to case. The profile includes nine Motion and EtherCAT blocks. Extend the list with verified types as needed. A known FB instance is exempt from the explicit initializer convention in `PLCOPEN-CP3`. `UncalledInstance` can report an instance whose fields are accessed without a call. No prefix wildcard or vendor library is required.

These checks do not infer runtime extents, prove argument compatibility across projects, or implement an entire vendor compiler. The byte conversion, time conversion and typed enumeration regressions check parsing only.

## Rules

The [Sysmac profile](iec_checker.sysmac.json) disables only `PLCOPEN-L17`. An `IF` or `ELSIF` without a final `ELSE` can express an intentional conditional update. An incomplete `IF` still causes a syntax error. Other detectors stay enabled.

To require an `ELSE` again, copy the profile and remove `PLCOPEN-L17` from `detectors.disabled`. To customize other rules, choose IDs from `bin/iec_checker --list-checks`. The `detectors.enabled` field is an exclusive allowlist when nonempty. Use an explicit empty JSON object with `--config` to compare the original rules on the new parser, regardless of inherited configuration.

Relevant vendor references are the **NJ/NX-series CPU Unit Software User's Manual**, W501-E1-54, section 6-3-7, and **NJ/NX-series Instructions Reference Manual**, W502-E1-49, SizeOfAry, pp. 2-514–2-515.
