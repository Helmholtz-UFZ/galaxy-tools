# SaQC tools

Galaxy wrappers for [SaQC](https://git.ufz.de/rdm-software/saqc) (System for
automated Quality Control).

| File | Origin |
| --- | --- |
| `saqc.xml` | **generated** — do not edit by hand |
| `test_macros.xml` | **generated** — do not edit by hand |
| `macros.xml` | hand maintained (version tokens, help macros, container, plot tests) |
| `saqc_executor.xml` | hand maintained (runs SaQC with a configuration file) |
| `json_to_saqc_config.py` | hand maintained (Galaxy form values → SaQC argument file) |
| `test-data/` | hand maintained (inputs and the expected `out.csv`) |
| `saqcgen/` | the generator, see below |

`saqc.xml` has one input form per SaQC method (`saqc.funcs.<module>.<method>`),
`test_macros.xml` has one planemo test per method variant. Both are produced from
the docstrings and type annotations of the *installed* SaQC, so the generated
files always belong to one specific SaQC release.

## Generating

The generator needs a Python environment with SaQC installed (plus `galaxyxml`)
and **must be run with the SaQC release that `macros.xml` pins**:

```bash
cd tools/saqc
python -m saqcgen --write     # rewrite saqc.xml and test_macros.xml
```

`--write` reports a warning if the installed SaQC differs from `@TOOL_VERSION@`
in `macros.xml`; regenerate in an environment of the pinned version instead of
accepting the warning.

Other modes:

```bash
python -m saqcgen --generate-tool   > saqc.xml          # print the tool XML
python -m saqcgen --generate-tests  > test_macros.xml   # print the tests
python -m saqcgen --check                               # rc != 0 if stale
python -m saqcgen --output-dir /tmp/x --write           # write elsewhere
python -m saqcgen --help
```

`--check` compares the committed files with what the generator would write, so it
is suitable for CI. `--output-dir` is useful when comparing two environments.

## Verifying a change

```bash
cd tools/saqc
python -m saqcgen --check
planemo lint saqc.xml saqc_executor.xml
planemo test --conda_auto_install saqc.xml saqc_executor.xml
python -m flake8 saqcgen json_to_saqc_config.py
```

`planemo test` runs one Galaxy job per generated test (around 40 minutes). The
expected output files are produced by the pinned SaQC, so they have to be
regenerated whenever the pinned version changes — with *that* SaQC version, never
by editing the numbers:

```bash
cd tools/saqc/test-data
saqc -c config.txt -d data.csv -d maint.csv -o out.csv           # executor test 1
saqc -c hydro_config.txt -d data.csv -d maint.csv -o hydro_out.csv  # executor test 2
```

## Tests derived from the SaQC documentation

The SaQC sources ship two kinds of runnable examples (docs/cookbooks/`*.rst` and
the `.. doctest::` blocks of the method docstrings, both rendered on
<https://rdm-software.pages.ufz.de/saqc/>).  Both were audited for this wrapper:

* **The MultivariateFlagging cookbook ships a verbatim production config** —
  `docs/resources/data/hydro_config.csv`.  It is committed as
  `test-data/hydro_config.txt` and runs as the second `saqc_executor` test on
  the same test data as the first one (`data.csv` + `maint.csv`, ~9 s).  It
  covers the steps the simplified `config.txt` omits: `correctDrift`,
  `processGeneric` with the free text `func=zScore(x)`, `assignKNNScore`,
  `flagByStray` and `transferFlags` with labels.
* **Tiny self-contained doctests** (inline data + expected flag output) exist
  for `transferFlags`, `propagateFlags`, `reindex` and `flagOffset`.  They are
  candidates for real-run tests with small data files, should the suite ever
  need per-method end-to-end coverage beyond the calibratePipeline test.
  (`andGroup`/`orGroup` had such a doctest too, but both take a `SaQC` object
  and are not in the tool, see below.)
* **The OutlierDetection cookbook runs through the form**, not through a config
  file: `flagUniLOF` on `sac254_raw` with the default cutoff, then with `1.3`
  and `1.1`, then a plot — the 4th test of `macros.xml` (~5 s).  When
  reproducing a "defaulted" call, leave such a parameter *empty* instead of
  choosing the literal the type selection offers first: `thresh='auto'` is a
  different algorithm step than `thresh=None`.
* **The DataRegularisation cookbook runs through the form too** (6th test), with
  one twist.  Its narrative is `align('SoilMoisture', target='SoilMoisture_bshift',
  freq='10min', method='bshift')` -- regularise into a *new* column and compare it
  to the untouched one.  Two things stand in the way of doing it literally:
  `target` is not a declared parameter of `align` (it arrives through
  `**kwargs`, so the generator never sees it), and a `data_column` picker can
  only offer the columns of the *input* dataset, so a column SaQC created cannot
  be selected by a later step.  Copying first solves both: `copyField` declares
  `target` (and offers the "New Column" case), so
  `copyField('SoilMoisture', target='SoilMoisture_orig')` followed by the
  in-place `align(freq='10min', method='bshift')` leaves the untouched series in
  `SoilMoisture_orig` and the regularised one in `SoilMoisture` -- the same two
  columns side by side, with the roles swapped.  SaQC merges the two indexes, so
  the output carries the timestamps of both.
* **What the other three cookbooks need** is out of reach: DriftDetection applies
  one call to a *group* of variables (`flagDriftFromNorm`, `handles_target=False`,
  which SaQC refuses to combine with a single-target config row), and
  ResidualOutlierDetection needs a rolling mean, which neither a lambda (rejected
  by the reader) nor the `func` expression language can express.  Calibrating
  Pipelines is an interactive `flagByClick` session plus `calibratePipeline`; the
  calibration half is the 2nd test of `macros.xml`.

Note on test numbers: `macros.xml` expands the generated tests first
(`<expand macro="config_tests"/>`) and then the hand-written ones, so
`planemo test --test_index N` counts the generated tests (83 of them) before the
hand-written block, and the second tool's tests afterwards.

**What cannot become config-file tests (limitation of SaQC, not of the
wrapper):** the config reader of SaQC 2.10 accepts keyword arguments only and
rejects lambda expressions (`ParsingError: invalid generic function construct:
Lambda`), and the `func` expression language it offers instead only knows the
operators of `saqc/parsing/environ.py` (`zScore`, `id`, `diff`, ...) — no rolling
operator, and a method call on the free variable is not even recognised as
using it.  So the cookbooks that are built on lambdas —
ResidualOutlierDetection (`processGeneric`/`flagGeneric` with `lambda x: ...`)
and the custom-model parts of DataRegularisation/CalibratingPipelines — only run
through the Python API.  The same applies to the free-text `func` fields of the
GUI tool: a user has to write a named call such as `zScore(x)`, not a `lambda`.
A method with a *mandatory* callable parameter is not in the tool at all
(`processGeneric`, `flagGeneric`, `rolling`), because no form input can express
it.  The same holds for a method that takes a *`SaQC` object*: `andGroup` and
`orGroup` combine the flags of several pipelines, and a config row always
belongs to one of them, so both are gone from the tool (a former hand-written
test of `orGroup` passed only because its `group` parameter never reached the
configuration file).

## Updating to a new SaQC release

1. Bump `@TOOL_VERSION@` (and `@VERSION_SUFFIX@` for a wrapper-only change) in
   `macros.xml`.
2. Create an environment with the new release, e.g. `mamba create -n saqc210 -c
   conda-forge -c bioconda saqc=2.10.1 galaxyxml`.
3. `python -m saqcgen --write` in that environment and read `git diff` — new,
   removed and re-typed methods show up here.
4. Update `json_to_saqc_config.py` if the SaQC call syntax changed, adjust
   `test-data/config.txt`, regenerate `test-data/out.csv` with the new release.
5. Verify as above.

`saqcgen` is written against the type system of SaQC ≥ 2.10 (`saqc.lib.types`,
`SaQCColumns`, `typing` aliases); older releases are not supported.

## Layout of `saqcgen`

| Module | Responsibility |
| --- | --- |
| `cli.py` | argument parsing, `--write`/`--check`, version warning |
| `introspect.py` | imports `saqc.funcs`, reads signatures and annotations, decides which parameters become inputs |
| `typespec.py` | one `TypeSpec` per accepted parameter type; drives widget, type label and test value |
| `params.py` | Galaxy input widgets (text, select, boolean, column, repeat, type-selection conditionals) |
| `samples.py` | example value for a `TypeSpec` (used by the generated tests) |
| `docs.py` | docstring cleanup and conversion of the parameter help to HTML |
| `tool.py` | assembles the tool XML (module/method repeat, root inputs) |
| `testmacros.py` | generates the planemo tests and their assertions |

Galaxy keeps the inputs of a tool and of its conditionals apart, so a SaQC
parameter keeps its name; only a column selection is suffixed (`_column`), so
`json_to_saqc_config.py` can tell a column of the input table (which it has to
translate to a column name) from a plain value.  A parameter that is named like
an input of the tool (`setFlags(data=...)` next to the `data` dataset) is
reported by the generator, because the two are hard to tell apart in a bug
report.

## Validators of the text inputs

Every text parameter carries at least one `regex` validator; where a parameter
is required an additional `empty_field` check rejects an empty form.  Galaxy
applies a validator with `re.match`, i.e. *a pattern has to anchor its own end*.
`empty_field` compares the value to `''` and takes no options, so a parameter
that is allowed to stay empty gets a pattern with an `(^$)|(...)` alternative
instead.

Galaxy has no multi-value `text` input: `multiple="true"` is silently ignored
for `type="text"` and the value arrives as one string (measured against Galaxy
26.1).  The three parameters that SaQC declares as `list[str]`
(`calibratePipeline.problems`, `calibratePipeline.problem_labels` and
`tools.plot.history`) are therefore plain text fields that ask for a list in the
syntax of the SaQC configuration file, e.g. `["filter", "spikes"]` —
`json_to_saqc_config.py` passes a value that starts with `[` through unchanged.
`tools.plot.history` also accepts a single string (`valid`).

The patterns for time spans (`params._VALIDATORS`) are deliberately *shape*
checks and not a re-implementation of the pandas grammar: pandas owns its alias
vocabulary and changes it between releases (pandas 3 dropped `1M`, `1H`, `1T` …
and added multi-unit offsets such as `1h30min`), so a fixed vocabulary would
block valid input sooner or later.  They are anchored and case insensitive and
let SaQC report the precise pandas error.  Note that `FreqStr` is validated by
SaQC with `pd.Timedelta` and not with `to_offset`, so it uses the timedelta
pattern, unlike `OffsetStr`.

## Left empty means "no value", not the empty string

Galaxy submits the empty string for a text input nobody touched, and `""` is not
the same as "not set" for SaQC: it validates the parameters it declares, so
`align(tolerance="")` fails with

```
tolerance.OffsetStr
  Input should be a valid string [type=string_type, input_value=NaT, input_type=NaTType]
```

`json_to_saqc_config.py` therefore passes `None` for an empty value, which makes
SaQC fall back to the default of the parameter.  It cannot decide that on its
own -- an empty `label=` *is* an empty string -- so the generator writes the list
of affected parameters into the tool as a hidden input,
`optional_parameters`, with one `method.parameter` entry per parameter that is
optional and does not take a string (`align.tolerance`, `reindex.tolerance`,
`resample.maxna`, `flagOffset.thresh`, `plot.max_gap`, ...).  The naming is what
`ParamPlan.empty_means_none` (`saqcgen/introspect.py`) decides; the converter
only looks up the method it is currently writing, so a name that is optional for
one method does not affect another method that declares it as a string.

Keeping the list in the tool rather than in the converter means it cannot drift
from the tool definition, and the entry is per method, which matters for a name
like `tolerance`: `align` and `reindex` take it as an optional duration,
`correctOffset` takes it as a mandatory one.

## Special characters in the parameters

The tool writes its parameters into the JSON of `<configfiles>`, so they never
reach the command line.  Galaxy does not care and replaces the characters it
cannot put on a command line in *every* value of the tool state (see
`lib/galaxy/security/object_wrapper.py`): `["filter"]` arrives as
`__ob____dq__filter__dq____cb__`, `#` as `__pd__`, a line break as `__cn__`,
and every character it does not know as `X`.  `json_to_saqc_config.py` would
have to decode all of that, and the `X` replacement cannot be undone.

`saqcgen/tool.py` therefore emits `<options sanitize="false"/>`, which turns the
encoding off for this tool.  It is safe here: the command interpolates only
dataset paths and the name of the parameter file, everything else is read from
the JSON.  A tool that interpolates free text into its command line must not do
this.

## Column pickers

A SaQC parameter that names a column (`SaQCFields`, `SaQCColumns`) becomes a
Galaxy `data_column` input with `data_ref="data"` and `use_header_names="true"`,
so Galaxy labels the choices with the header of the input table (`c3: level_raw`)
instead of the bare index.  Galaxy submits the index either way (`c3` -> `3`),
and it counts the columns from 1, so `json_to_saqc_config.py` subtracts one when
it looks the name up in the header of the input table (`translateColumn`).
Misreading that offset is silent: every column selection would shift by one and
picking the last column would fail with `ERROR_CONVERSION_FAILED` instead.

Galaxy only reads the header of a *single* dataset (or of a dataset collection):
the tool's `data` input holds several tables (`multiple="true"`), so Galaxy falls
back to `Column: 3`.  The attribute is inert in that case -- it costs nothing and
starts working as soon as the picker refers to a single table (a Galaxy fix for
the list case would be enough, the option values stay the same).

### Several columns at once

SaQC's column types are all `RootModel[Union[str, list[str]]]` -- `SaQCFields`
("existing variable name(s) or regular expression matching them"),
`NewSaQCFields` and `SaQCColumns` -- so every column picker of the tool is a
multi-select (`multiple="true"`).  Whether that is also a list in the generated
configuration depends on what SaQC can execute, and that is decided by
`plan_rows` in `json_to_saqc_config.py`, because a row of a SaQC configuration
file can only ever address one target:

```python
# saqc/parsing/reader.py
if "field" in kws:
    kws["target"] = self.field      # an explicit target is overwritten
else:
    kws["field"] = self.field       # the varname is the field
```

So a row's variable name is its target as soon as the row names a `field`, and
two cases remain:

* **One target for several fields** (a method that handles its own target, e.g.
  `assignKNNScore`): one row, named after the target, with the fields as a list --
  `kNN_scores; assignKNNScore(field=["level_z", "water_z", "sac_z"], freq="20D")`.
  This is how `hydro_config.txt` uses it.
* **Everything else** needs one row per column, because SaQC's register rejects a
  multi field call whose target is a single name (`expected the same number of
  'field' and 'target' values`).  In-place flagging of two columns is therefore
  two rows: `sac254_raw; flagRange(min=24)` and `level_raw; flagRange(min=24)`.
  A `plot` step gets one row and one `plot_<n>` file per column.

A target *list* is paired with the fields (that is the `zip()` SaQC would do), so
selecting two columns and two targets is again one row per pair.

### `target` is a name, not only a column

Several parameters take a column *name*, not (only) a column of the input
table: `target` (`SaQCColumns | NewSaQCFields | None`), `new_name` of
`renameField` (`NewSaQCFields`) and `target` of `copyField`, `transferFlags`,
`assignKNNScore`/`assignLOF`, `flagGeneric`, `processGeneric` and `rolling`.

A column picker cannot express that: it only offers the columns of the input
table, and SaQC *rejects* a `NewSaQCFields` value that already exists
(`checkNewFields` in `saqc/lib/checking.py`).  So the two SaQC types get two
inputs (`saqcgen/introspect.py::_field_specs`):

* `SaQCFields`/`SaQCColumns` -> a column picker (`data_column`),
* `NewSaQCFields` -> a text input with the shape check of a column name
  (`saqcgen/params.py::_COLUMN_NAME_PATTERN`), because the name ends up as a
  column of the output and as a keyword argument of the config line.

A parameter annotated with both becomes a type selection, so `target` offers
"Existing Column" (overwrite an existing column, the default and the first
option) or "New Column" (create one) -- and `renameField` is usable from the
form again.  `json_to_saqc_config.py`
tells the two apart by the value: a number is the 1-based index of a picked
column, anything else is a name and is passed to SaQC unchanged
(`_column_indices`).  Several columns *and* a new name still means one config row
per column (see above), each writing to the same target -- `assignKNNScore` and
`assignLOF` are the ones that take the field list in a single row instead
(`handles_target`).

A regular expression (`SaQCFields` accepts one, e.g. `".*_raw"`) is *not*
reachable from the form: SaQC only expands a regex in the variable name of a
config line (`saqc/parsing/reader.py`), and the wrapper always writes concrete
column names there.

## Plots

A `tools.plot` step saves a figure into the working directory of the job, which
the `plots` output collection then picks up (`discover_datasets` on `*.png`).
The file name is *not* asked for: `path` is what `SaQC.plot` uses to switch
between an interactive window (`path=None`, useless without a display) and
saving a figure, so it is plumbing, not an analysis parameter.

`json_to_saqc_config.py` therefore writes `path="plot_<n>"` for the n-th plot
step (`saqcgen/introspect.py` lists `path` in `WRAPPER_PARAMETERS`, so the input
is not rendered at all).  Every plot step gets its own file, so two steps cannot
overwrite each other -- the collection holds `plot_1`, `plot_2`, ...; rename the
datasets in the history if you want telling names.

## calibratePipeline

`optisaqc.calibratePipeline` optimizes a pipeline of problems against a
supervised field.  It has two ways of handing the result back: it registers the
optimized pipeline as a new method of the in-memory `SaQC` object under `name`
(which no later step of a Galaxy run can call), and it dumps it as a config file
below `log_path` when `log_config` is set.  Only the second one is visible after
the job, so the wrapper always takes it:

* `log_path`, `log_config` and `log_pop` are in `WRAPPER_PARAMETERS`, so they are
  not rendered, and `json_to_saqc_config.py` writes `log_config=True`,
  `log_pop=False` and `log_path="optisaqc_<n>"` for the n-th calibrating step.
  SaQC needs a *folder* to log into, so the number keeps two steps apart.
* The `optimized_configs` output collection discovers
  `optisaqc_\d+/config.csv` below the working directory (`recurse="true"` plus
  `match_relative_path="true"`, because the pattern has to see the folder).  Its
  filter only creates it when a `calibratePipeline` step is configured, so the
  other tests keep counting two outputs.

`log_pop` is deliberately off: it writes a population dump per problem into the
same folder, and nothing collects those files.

Note that SaQC 2.10 aborts this method for several problem classes with
`ValueError: cannot reshape array of size 0 into shape (1,)` (the score line of a
generation without a single feasible individual) or
`AttributeError: 'NaTType' object has no attribute 'resolution_string'` (a problem
that scales a frequency parameter); `problems=["filter"]` is the one the test in
`macros.xml` uses.  `problem_labels` takes the *labels* of earlier flagging
steps, and SaQC labels a call after the method name unless a `label` is given,
so `["flagRange"]` refers to a preceding `flagRange` step.  Both parameters are
single line text fields that take a list in the syntax of the SaQC configuration
file (see *Validators of the text inputs*).

## Round trip: a configuration written by one step, read by another

`optisaqc.applyConfig` takes a config file and runs it against a field, so the
file `calibratePipeline` writes can be fed back into the tool.  Two things are
needed to make it reachable:

* The `self` of `applyConfig` carries no `SaQC` annotation (the method is
decorated with `@flagging()`), so the type based discovery of `introspect.py`
skips it.  `EXTRA_METHODS` names it explicitly, and `FILE_PARAMETERS` declares
its `path` parameter as a file of the given datatypes, which `params._file`
turns into a `data` input.  `name` stays hidden: it registers the config as a
method of the in-memory `SaQC` object, which no later Galaxy job could call.
* Galaxy leaves `data` parameters out of the dump of `<configfiles><inputs/>`
(`wrapped_json.py` returns `SKIP_INPUT` for `data_style=None`), so the tool asks
for `data_style="staging_path_and_source_path"`.  The path of a data set in a
Galaxy job is `dataset_<uuid>.dat`, so the `element_identifier` of that dump is
the only readable name for the file, and it is what the converter quotes in the
comment of the applied config.

The wrapper does **not** emit an `applyConfig(path=...)` row: the converter
reads the file and writes its steps into the generated configuration (see
`print_applied_config`), prefixed with a `# applyConfig: <file> as "<field>"`
comment.  This keeps `config_out` a standalone runnable config, and it avoids the
data type trap of `SaQC.applyConfig`, which runs the file with the default
`scheme='simple'` and then feeds a *string* flag series to the next step.
Inlining means renaming the file's variable to the selected column, which is
what `applyConfig` does internally: the first row of the file names the variable
the config was written for, and a config from `calibratePipeline` names it
`VAR<uuid>`.  Only whole names are rewritten, so the names a calibrated config
derives from its field (`<field>__TEMP_0`, `<field>__TEMP_0_M_0`) keep theirs.

Three tests in `macros.xml` cover the path: the `config_out` of a `flagRange`
step applied to the same data, a `calibratePipeline` artefact applied to the
data it was fitted for, and a lowpass artefact whose derived field names are
asserted.  Their input files are committed (`test-data/applyconfig/`), because
the point of the tests is that the tool reads what it wrote.

## Help texts

Galaxy renders the `help` attribute of a parameter as **HTML** (the `default`
profile of its `v-sanitize-html` directive, `FormElement.vue`); the
`restructuredtext`/`markdown` formats are only honoured for the `help` element
of the tool itself.  (A `help_format` attribute on a `param` is read by
`ToolParameter` but is not part of `galaxy.xsd`, so it does not pass the schema
check of the ToolShed.)

The SaQC docstrings are reStructuredText, so `docs.py` converts the part that
Galaxy would otherwise show as source: inline literals (``literal`` as well as
the single-backtick spelling `literal` SaQC uses) become `<code>`, bullet lists
become `<ul>`/`<li>` and the blocks of a description are separated by `<br>`.
Labels and option texts are rendered as plain text, so they get the markup
stripped instead.

Dangling footnote references (`See [1] for details`) are dropped from a
parameter help: the footnotes themselves are defined in the `References`
section of the method, which is part of the tool help, not of the description of
a single parameter.  Array indices such as `t[k][0]` are left alone.

## Labels of the type selection

A SaQC parameter that accepts several input formats is entered as a
conditional with one option per format.  The option text is built by
`typespec.friendly_name`: a short, non technical term followed by the SaQC type
hint in parentheses, e.g. `Sampling Frequency (OffsetStr)` or
`Time Duration (pandas.Timedelta)`.  The term never exceeds three words, so the
dropdown stays readable, and the hint keeps the label findable for someone
reading the SaQC documentation (`pd.` is expanded, a constrained number such as
`(Int >= 1)` is reduced to `int`, because the bounds are enforced by the input).
