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

## Local data flow

Switch on `analysis.local_dataflow` in the configuration, use the Sysmac profile or select an individual rule in `detectors.enabled`. With an empty configuration the two rules are off. `detectors.disabled` can turn either one off in the profile.

```iecst
FUNCTION_BLOCK SelectValue
VAR_INPUT update : BOOL; END_VAR
VAR_TEMP value : INT; END_VAR
VAR_OUTPUT result : INT; END_VAR
IF update THEN
    value := 5;
    value := 6;
END_IF;
result := value;
END_FUNCTION_BLOCK
```

- `DeadStore` reports the assignment of 5. Every continuation overwrites it before a read. Reads in expressions and array indexes count. An exit, a possible cycle without an overwrite or a partial write prevents a proof. A last store can be observed through the outputs or in the next scan. The rule never recommends dropping a right-hand side with side effects.
- `ReadBeforeWrite` reports the read at `result := value`. When `update` is false the temporary has no preceding assignment. The check looks for the first such read on each structural path for function locals and `VAR_TEMP`. A declaration initializer counts as a write. For ordinary program and FB locals it also requires a competing path with a write. These reports highlight a possible dependency on prior state, which may be intentional. Outputs are checked for overwrites only.
- JSON diagnostics carry a JSON string in `context` with `variable` and `storage`. A dead store includes the possible first `overwrite_lines`. When a competing write exists, a read can include a sample `write_line` and the first diverging `branch_line`, `branch_kind` and `branch_edge` on the path lacking that write. CASE arms are numbered from one, in source order. Lines are one-based.

The graph orders reads before writes and models IF/ELSIF, CASE with a fall-through when ELSE is absent, loops, EXIT, CONTINUE and RETURN. Literal Boolean guards and integer FOR bounds narrow the paths. Calls evaluate actual inputs and indexes before explicit `=>` results. An explicit EN can suppress output updates. Formal names are separate from locals.

Before issuing a read warning the checker revisits paths without a write. It tracks literal Boolean assignments and direct tests of local flags, including NOT. A flag can eliminate a contradictory path only while all incoming paths agree on its value. Flags passed directly into calls or exposed through recognized references are excluded from this refinement.

Scope is one ST body at a time. Both rules target whole elementary scalars and skip explicitly retained, constant, located, external, input and in-out storage, aggregate targets and recognized REF escapes. Selector writes are barriers. Subscript reads point at the enclosing variable. A name in a positional argument is treated as an input when the signature is unavailable. The analysis does not resolve indirect effects, implicit output conventions, aliases across POUs, tasks, vendor initialization defaults or general correlations between expressions. A structural path may be infeasible at runtime. Review each finding in context.

## Rules

The [Sysmac profile](iec_checker.sysmac.json) disables only `PLCOPEN-L17`. An `IF` or `ELSIF` without a final `ELSE` can express an intentional conditional update. An incomplete `IF` still causes a syntax error. Other detectors stay enabled.

To require an `ELSE` again, copy the profile and remove `PLCOPEN-L17` from `detectors.disabled`. To customize other rules, choose IDs from `bin/iec_checker --list-checks`. The `detectors.enabled` field is an exclusive allowlist when nonempty. Use an explicit empty JSON object with `--config` to compare the original rules on the new parser, regardless of inherited configuration.

Relevant vendor references are the **NJ/NX-series CPU Unit Software User's Manual**, W501-E1-54, section 6-3-7, and **NJ/NX-series Instructions Reference Manual**, W502-E1-49, SizeOfAry, pp. 2-514–2-515.
