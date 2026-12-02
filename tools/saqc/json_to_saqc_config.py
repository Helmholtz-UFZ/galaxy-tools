#!/usr/bin/env python

import json
import math
import os
import re
import sys
import traceback
from typing import Any, Collection, Dict, FrozenSet, List, Optional, Tuple

import numpy as np


def translateColumn(inputData: str, index: int) -> str:
    """
    Reads a CSV header and returns the name of the column at ``index``.

    ``index`` is the value of a Galaxy ``data_column`` parameter, which counts
    the columns from 1 (the first column has the value 1), whereas numpy counts
    from 0 -- hence the offset below.
    """
    if index < 1:
        raise ValueError(f"column indices start at 1, got {index}")
    try:
        with open(inputData, "r") as f:
            columns = f.readline()
            array = np.array(columns.strip().split(","))
            return array[index - 1]
    except Exception as e:
        print(
            f"Could not open dataset '{inputData}' to read header. Error: {e}",
            file=sys.stderr,
        )
        raise


def load_inputs() -> Tuple[Dict[str, Any], str]:
    """
    Loads JSON params and data file path from sys.argv. Exits on error.

    Returns:
        Tuple[Dict[str, Any], str]: (params_from_galaxy, primary_input_file)
    """
    try:
        infile = sys.argv[1]
        with open(infile) as fh:
            params_from_galaxy = json.load(fh)
    except Exception as e:
        sys.stderr.write(
            f"Error opening or reading JSON file {infile}: {type(e).__name__} - {e}\n"
        )
        sys.exit(1)

    primary_input_file = None
    try:
        primary_input_file = sys.argv[2]
    except IndexError:
        sys.stderr.write(
            "FATAL: No second argument handed to the script (data path).\n"
        )
        sys.exit(2)

    if not primary_input_file:
        sys.stderr.write("FATAL: could not read input data path sys.argv[2] .\n")
        sys.exit(2)

    return params_from_galaxy, primary_input_file


def _column_indices(value: Any) -> Optional[List[int]]:
    """The column indices in ``value``, or ``None`` if it holds names.

    A column picker of Galaxy submits the 1-based index of the column, while the
    text input that names a column SaQC creates (``NewSaQCFields``) submits the
    name itself.  So a value that is not a whole number is a name and is passed
    to SaQC unchanged.
    """
    values = value if isinstance(value, list) else [value]
    indices = []
    for item in values:
        try:
            indices.append(int(item))
        except (TypeError, ValueError):
            return None
    return indices or None


def process_main_column(
    params_to_process: Dict[str, Any], primary_input_file: str, method_name: str
) -> Tuple[List[str], Dict[str, Any]]:
    """
    Finds, translates, and removes the main column ('field' or 'target').

    A column picker of SaQC columns allows several columns (``SaQCFields`` and
    ``SaQCColumns`` are both ``Union[str, list[str]]``), so a list is returned.

    Args:
        params_to_process: The parameter dictionary for this method.
        primary_input_file: Path to the data file for column translation.
        method_name: The current method name (for error logging).

    Returns:
        Tuple[List[str], Dict[str, Any]]: (column names, remaining_params)
    """
    raw_field_val = None

    if "field" in params_to_process:
        raw_field_val = params_to_process.pop("field")
    elif _column_indices(params_to_process.get("target")) is not None:
        # a method applied through its target: the name in ``target`` is the
        # column SaQC writes to, which is only the main column if it is a
        # selection of the input table (a *new* name is passed on as an
        # argument, see ``plan_rows``)
        raw_field_val = params_to_process.pop("target")

    if raw_field_val is None:
        return ["no_field_applicable"], params_to_process

    try:
        indices_from_galaxy = (
            raw_field_val if isinstance(raw_field_val, list) else [raw_field_val]
        )
        column_names = [
            translateColumn(primary_input_file, int(index_str))
            for index_str in indices_from_galaxy
        ]
        if not column_names:
            raise ValueError("no column was selected")
        return column_names, params_to_process

    except Exception as e:
        sys.stderr.write(
            f"FATAL: translateColumn failed for MAIN column of method '{method_name}' with index '{raw_field_val}'. Error: {e}\n"
        )
        traceback.print_exc(file=sys.stderr)
        return [f"ERROR_CONVERSION_FAILED_{raw_field_val}"], params_to_process


def plan_rows(
    field_names: List[str], target: Any
) -> List[Tuple[str, Dict[str, Any], bool]]:
    """
    Decides the configuration rows a (possibly multi column) selection needs.

    SaQC's configuration reader sets the target of a row to the row's variable
    name whenever the row also names a ``field``
    (``saqc/parsing/reader.py``: ``if "field" in kws: kws["target"] =
    self.field``).  A row therefore always has exactly one target, which has
    two consequences:

    * a single target that covers several fields (a method that handles its
      own target, e.g. ``assignKNNScore``) is one row: the variable name is the
      target and the fields are passed as a list,
    * everything else needs one row per field, because a *list* of targets
      cannot be addressed from a row -- SaQC's register would reject a multi
      field call whose target is a single name
      (``expected the same number of 'field' and 'target' values``).

    Returns:
        List[Tuple[str, Dict[str, Any], bool]]: (varname, extra arguments,
        whether the fields are passed as the ``field`` argument) per row.
    """
    if len(field_names) == 1:
        extra = {} if target is None else {"target": target}
        return [(field_names[0], extra, False)]

    if isinstance(target, list):
        if len(target) == len(field_names):
            # one target per field: same as the zip() SaQC would do
            return [(f, {"target": t}, False) for f, t in zip(field_names, target)]
        sys.stderr.write(
            f"WARNING: {len(field_names)} columns were selected but {len(target)} "
            "targets; ignoring the targets.\n"
        )
        return [(f, {}, False) for f in field_names]

    if target:
        # one target for several fields: the row is named after the target
        return [(target, {}, True)]

    return [(f, {}, False) for f in field_names]


#: suffix of the input of a column selection of a type selection
COLUMN_SUFFIX = "_column"

#: prefix of the file a plot step writes, the number of the plot step is appended.
#: ``SaQC.plot`` saves the figure to the ``path`` it is given, so the tool does not
#: ask for that name: every plot step gets its own file, nothing is overwritten.
PLOT_PATH_PREFIX = "plot"

#: the hidden input that names the parameters whose empty value means "no value"
#: (``align.tolerance``, ``resample.maxna``, ...).  Galaxy submits the empty
#: string for an untouched text input, but SaQC validates the parameter it
#: declares: ``align(tolerance="")`` is not a duration, it is a validation error
#: (``tolerance.OffsetStr  Input should be a valid string [input_value=NaT]``).
#: The generator knows which parameters these are and writes them into the tool,
#: so the list cannot drift from the tool definition.
OPTIONAL_PARAMETERS_INPUT = "optional_parameters"

#: prefix of the folder a calibratePipeline step writes its logs into, the number of
#: the step is appended.  ``SaQC.calibratePipeline`` insists on a *folder* to write
#: to and dumps the optimized pipeline as ``config.csv`` into it; the folder is what
#: the ``optimized_configs`` output collects, so no step can overwrite another.
OPTIMIZED_CONFIG_PREFIX = "optisaqc"

#: the method that applies a configuration file.  SaQC's ``applyConfig`` renames
#: the data column to the name the file is written in and executes the file's
#: steps on it.  The wrapper writes those steps instead of the call: the tool
#: runs with the default ``--scheme simple``, which turns the flag column into a
#: string series, and ``applyConfig`` rejects that
#: (``ValueError: dtype must be float or categorical``).
APPLY_CONFIG_METHOD = "applyConfig"


def empty_means_none(inputs: Dict[str, Any], method: str) -> FrozenSet[str]:
    """
    The parameters of ``method`` whose empty value the converter turns into None.

    The tool carries the full list as ``"<method>.<parameter>"`` entries, so a
    name that is optional for one method does not affect another method that
    declares it as a string.
    """
    entries = inputs.get(OPTIONAL_PARAMETERS_INPUT) or ""
    prefix = f"{method}."
    return frozenset(
        entry.replace(prefix, "", 1)
        for entry in entries.split(",")
        if entry.startswith(prefix)
    )


def saqc_parameter_name(input_name: str) -> str:
    """
    The SaQC parameter name of a Galaxy input name.

    Almost every input is named after the SaQC argument it sets.  The exception
    is the column selection of a type selection: it is named ``<name>_column``,
    so a column of the input table can be told apart from a plain value.
    """
    if input_name.endswith(COLUMN_SUFFIX):
        return input_name[: -len(COLUMN_SUFFIX)]
    return input_name


def process_parameters(
    params_to_process: Dict[str, Any],
    primary_input_file: str,
    empty_means_none: Collection[str] = frozenset(),
) -> Dict[str, Any]:
    """
    Processes remaining params: resolves conditionals, translates secondary
    columns (like 'target' or '*field*'), and handles 'None' values.

    Args:
        empty_means_none: names of the parameters for which an empty value has
            to be passed on as ``None`` (see ``OPTIONAL_PARAMETERS_INPUT``).
    """
    saqc_args_dict = {}

    for param_key, param_value_json in params_to_process.items():
        if param_key.endswith("_selector"):
            continue

        actual_param_name_for_saqc = saqc_parameter_name(param_key)
        current_value_for_saqc = param_value_json
        # whether the value is the index of a column of the input table
        is_column_selection = param_key.endswith(COLUMN_SUFFIX)

        # Resolve conditionals (e.g., `param_cond`)
        if isinstance(param_value_json, dict) and param_key.endswith("_cond"):
            # the inputs nested in a conditional are named after the
            # conditional, not after the SaQC argument
            nested_name = param_key[: -len("_cond")]
            actual_param_name_for_saqc = saqc_parameter_name(nested_name)
            inner_params = param_value_json.copy()
            inner_params.pop(f"{nested_name}_selector", None)

            if len(inner_params) == 1:
                inner_name, current_value_for_saqc = next(iter(inner_params.items()))
                is_column_selection = inner_name.endswith(COLUMN_SUFFIX)
            else:
                # Handle special tuples/slices
                is_column_selection = False
                if f"{nested_name}_start" in inner_params:
                    start = inner_params.get(f"{nested_name}_start")
                    end = inner_params.get(f"{nested_name}_end")
                    current_value_for_saqc = (
                        f"slice({start}, {end})"
                        if start is not None or end is not None
                        else None
                    )
                elif f"{nested_name}_min" in inner_params:
                    min_val = inner_params.get(f"{nested_name}_min")
                    max_val = inner_params.get(f"{nested_name}_max")
                    current_value_for_saqc = (
                        f"({min_val}, {max_val})"
                        if min_val is not None or max_val is not None
                        else None
                    )
                else:
                    current_value_for_saqc = None

        # Skip empty lists
        if isinstance(current_value_for_saqc, list) and not current_value_for_saqc:
            continue

        # Handle 'None' values
        if current_value_for_saqc == "__none__":
            saqc_args_dict[actual_param_name_for_saqc] = None
        elif (
            isinstance(current_value_for_saqc, str)
            and current_value_for_saqc == ""
            and actual_param_name_for_saqc in empty_means_none
        ):
            saqc_args_dict[actual_param_name_for_saqc] = None

        # Translate secondary column params (the column selection of a type
        # selection is named ``<name>_column``, a plain name is not an index)
        elif (
            is_column_selection
            or (
                (
                    "field" in actual_param_name_for_saqc.lower()
                    or actual_param_name_for_saqc in ["target", "reference"]
                )
                and _column_indices(current_value_for_saqc) is not None
            )
        ):
            try:
                indices_from_galaxy = []
                if isinstance(current_value_for_saqc, list):
                    indices_from_galaxy = current_value_for_saqc
                else:
                    indices_from_galaxy = [current_value_for_saqc]

                column_names = []
                for index_str in indices_from_galaxy:
                    index_int = int(index_str)
                    name = translateColumn(primary_input_file, index_int)
                    column_names.append(name)

                if isinstance(current_value_for_saqc, list):
                    saqc_args_dict[actual_param_name_for_saqc] = column_names
                else:
                    saqc_args_dict[actual_param_name_for_saqc] = column_names[0]

            except Exception as e:
                sys.stderr.write(
                    f"FATAL: translateColumn failed for PARAMETER '{actual_param_name_for_saqc}' with index '{current_value_for_saqc}'. Error: {e}\n"
                )
                traceback.print_exc(file=sys.stderr)
                saqc_args_dict[actual_param_name_for_saqc] = (
                    f"ERROR_CONVERSION_FAILED_{current_value_for_saqc}"
                )

        # Add normal parameter
        else:
            saqc_args_dict[actual_param_name_for_saqc] = current_value_for_saqc

    return saqc_args_dict


def unwrap_dataset(value: Any) -> Any:
    """
    The path of a Galaxy dataset parameter.

    The tool asks Galaxy for ``data_style="staging_path_and_source_path"``, so
    a data parameter arrives as a dictionary (``staging_path``,
    ``source_path``, ``element_identifier``, ...), while the tests of the tool
    pass the bare path of the data set.
    """
    if isinstance(value, dict):
        return value.get("source_path") or value.get("path")
    return value


def dataset_name(value: Any) -> str:
    """
    The name of a Galaxy data set, for a message that names the file.

    A Galaxy run only sees the file of the data set (``dataset_<uuid>.dat``), so
    the name the data set has in the history is the more readable one.
    """
    if isinstance(value, dict) and value.get("element_identifier"):
        return value["element_identifier"]
    return os.path.basename(unwrap_dataset(value) or "")


def config_steps(path: str) -> List[Tuple[str, str]]:
    """
    The ``(varname, test)`` rows of a SaQC configuration file.

    SaQC's reader takes the first row it reads as the header of the table and
    ignores everything behind a ``#`` (``saqc/parsing/reader.py:_readLines``),
    so a file whose first line is not a header silently loses its first step.
    The same rules are applied here: the first row is discarded and comment or
    empty lines are skipped.
    """
    steps: List[Tuple[str, str]] = []
    with open(path, encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            row = line.split("#", 1)[0].strip()
            if not row:
                continue
            parts = [part.strip() for part in row.split(";")]
            if len(parts) != 2:
                raise ValueError(
                    f"{path}:{number}: a configuration row needs exactly two "
                    f"columns (variable and tests), but {len(parts)} were found"
                )
            steps.append((parts[0], parts[1]))
    if len(steps) < 2:
        raise ValueError(f"'{path}' holds no configuration step")
    return steps[1:]


def rename_column(text: str, old: str, new: str) -> str:
    """
    Replace the variable ``old`` in one row of a configuration by ``new``.

    Only whole names are replaced: the names a calibrated configuration derives
    from the field it was fitted for (``<field>__TEMP_0``) are created by the
    configuration itself and keep their name -- ``SaQC.applyConfig`` renames the
    data column and nothing else.
    """
    if not old or old == new:
        return text
    return re.sub(rf"(?<![\w.]){re.escape(old)}(?![\w.])", lambda _: new, text)


def print_applied_config(dataset: Any, column: str) -> None:
    """
    Write the steps of the configuration file ``dataset`` for ``column``.

    The file is bound to the variable it was written for: a configuration that
    ``calibratePipeline`` optimised is written for a random ``VAR<uuid>`` name.
    Applying it to a column means rewriting that name, which is what SaQC's
    ``applyConfig`` does internally when it renames the column.
    """
    path = unwrap_dataset(dataset)
    steps = config_steps(path)
    focus = steps[0][0]
    print(
        f'# {APPLY_CONFIG_METHOD}: {dataset_name(dataset)} as "{column}"',
        flush=True,
    )
    for varname, test in steps:
        print(
            f"{rename_column(varname, focus, column)}; "
            f"{rename_column(test, focus, column)}",
            flush=True,
        )


def format_flag_value(value: str) -> Optional[str]:
    """
    Writes the ``flag`` parameter the way SaQC expects it.

    A flag is either the name of a flag of the flagging scheme (``BAD``) or a
    numeric value (``255``). The tool asks for it as text, so a numeric flag
    arrives as a string, but SaQC rejects ``flag="255.0"`` -- a string is only
    accepted if it names a known flag. Returns ``None`` for a flag name.
    """
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return str(int(number)) if number.is_integer() else repr(number)


def format_saqc_value(v_saqc_raw: Any, k_saqc: str) -> Optional[str]:
    """
    Formats a Python value into a SaQC-compatible string.

    Handles 'inf', 'nan', bools, lists, and Galaxy-specific dicts
    (tuples, key-value repeats). Returns None if the param should be skipped.

    Args:
        v_saqc_raw: The raw Python value (e.g., True, 1.0, "inf").
        k_saqc: The parameter name (needed for 'func' logic).

    Returns:
        Optional[str]: The formatted string (e.g., "True", '["a", "b"]').
    """
    v_str_repr = ""

    if v_saqc_raw is None:
        return None

    elif isinstance(v_saqc_raw, bool):
        v_str_repr = "True" if v_saqc_raw else "False"

    elif isinstance(v_saqc_raw, (float, int)):
        if v_saqc_raw == float("inf"):
            v_str_repr = "float('inf')"
        elif v_saqc_raw == float("-inf"):
            v_str_repr = "float('-inf')"
        elif isinstance(v_saqc_raw, float) and math.isnan(v_saqc_raw):
            v_str_repr = "float('nan')"
        else:
            v_str_repr = repr(v_saqc_raw)

    elif isinstance(v_saqc_raw, str):
        val_lower = v_saqc_raw.lower()
        numeric_flag = format_flag_value(v_saqc_raw) if k_saqc == "flag" else None
        if numeric_flag is not None:
            v_str_repr = numeric_flag
        elif val_lower == "inf":
            v_str_repr = "float('inf')"
        elif val_lower == "-inf":
            v_str_repr = "float('-inf')"
        elif val_lower == "nan":
            v_str_repr = "float('nan')"
        elif "func" in k_saqc.lower():
            v_str_repr = v_saqc_raw
        elif v_saqc_raw.startswith(("slice(", "(", "[", "'", '"')):
            v_str_repr = v_saqc_raw
        else:
            escaped_v = v_saqc_raw.replace("\\", "\\\\").replace('"', '\\"')
            v_str_repr = f'"{escaped_v}"'

    elif isinstance(v_saqc_raw, list):
        if v_saqc_raw and isinstance(v_saqc_raw[0], dict):
            inner_dict = v_saqc_raw[0]
            # Galaxy tuple repeat
            if f"{k_saqc}_pos0" in inner_dict:
                pos0_val_raw = inner_dict.get(f"{k_saqc}_pos0")
                pos1_val_raw = inner_dict.get(f"{k_saqc}_pos1")

                def format_tuple_val(val):
                    if val is None:
                        return "None"
                    if isinstance(val, str):
                        if val.startswith("'") and val.endswith("'"):
                            return val
                        if val.lower() in ["np.mean", "np.min", "np.max", "np.std"]:
                            return val
                        return f'"{val}"'
                    if isinstance(val, (int, float)):
                        return str(val)
                    return repr(val)

                v_str_repr = f"[{format_tuple_val(pos0_val_raw)}, {format_tuple_val(pos1_val_raw)}]"

            # Galaxy dict repeat
            elif "key" in inner_dict:
                dict_items = [f'"{i["key"]}": "{i["value"]}"' for i in v_saqc_raw]
                v_str_repr = f"{{{', '.join(dict_items)}}}"

            else:  # Fallback for unknown dict list
                v_str_repr = f"[{', '.join(map(str, v_saqc_raw))}]"

        else:  # Normal list (e.g., from "multiple: True" text/select)
            formatted_list_items = []
            for item in v_saqc_raw:
                if isinstance(item, str):
                    formatted_list_items.append(f'"{item}"')
                else:
                    formatted_list_items.append(str(item))
            v_str_repr = f"[{', '.join(formatted_list_items)}]"

    else:
        sys.stderr.write(
            f"Warning: Param '{k_saqc}' has unhandled type {type(v_saqc_raw)}. Converting to string representation: '{str(v_saqc_raw)}'.\n"
        )
        v_str_repr = repr(v_saqc_raw)

    return v_str_repr


def main():
    """
    Main script execution logic.
    """
    print("varname; function")

    try:
        params_from_galaxy, primary_input_file = load_inputs()
    except SystemExit:
        return

    sys.stderr.write(f"INFO: Use data path as column name: {primary_input_file}\n")

    plot_count = 0
    calibrated_count = 0

    for r_method_set in params_from_galaxy.get("methods_repeat", []):
        method_str_for_error = "unknown_method_in_repeat"
        field_str_for_error = "unknown_field_in_repeat"

        try:
            # Extract method and parameters
            method_cond_params = r_method_set.get("module_cond", {}).get(
                "method_cond", {}
            )
            if not method_cond_params:
                sys.stderr.write(
                    f"Warning: Skipping a methods_repeat entry due to missing/empty method_cond: {r_method_set}\n"
                )
                continue

            params_to_process = method_cond_params.copy()
            method = params_to_process.pop("method_select", "unknown_method")
            method_str_for_error = method

            if method == "calibratePipeline":
                # log_config writes the optimized pipeline as a config file, which
                # is the only way the result can leave a Galaxy run; log_pop would
                # add a population dump per problem that nothing collects
                params_to_process["log_config"] = True
                params_to_process["log_pop"] = False

            # Process the main column(s)
            field_names, params_to_process = process_main_column(
                params_to_process, primary_input_file, method
            )
            field_str_for_error = ",".join(field_names)

            # Process remaining parameters (incl. secondary columns)
            saqc_args_dict = process_parameters(
                params_to_process,
                primary_input_file,
                empty_means_none(params_from_galaxy, method),
            )
            target = saqc_args_dict.pop("target", None)

            for varname, extra_args, field_as_argument in plan_rows(
                field_names, target
            ):
                # every row gets its own plot file / configuration folder, so
                # several selected columns cannot overwrite each other
                if method == "plot":
                    plot_count += 1
                    saqc_args_dict["path"] = f"{PLOT_PATH_PREFIX}_{plot_count}"
                if method == "calibratePipeline":
                    calibrated_count += 1
                    saqc_args_dict["log_path"] = (
                        f"{OPTIMIZED_CONFIG_PREFIX}_{calibrated_count}"
                    )

                row_args = dict(saqc_args_dict)
                row_args.update(extra_args)
                if field_as_argument:
                    # several fields, one target: the target is the row's
                    # variable name, the fields are passed as a list
                    row_args["field"] = field_names

                if method == APPLY_CONFIG_METHOD:
                    print_applied_config(row_args.pop("path"), varname)
                    for k_saqc in sorted(row_args):
                        sys.stderr.write(
                            f"Warning: '{k_saqc}' is not supported by "
                            f"{APPLY_CONFIG_METHOD} in the wrapper and is ignored\n"
                        )
                    continue

                # Format parameter strings for SaQC
                param_strings_for_saqc_call = []
                for k_saqc, v_saqc_raw in sorted(row_args.items()):
                    v_str_repr = format_saqc_value(v_saqc_raw, k_saqc)
                    if v_str_repr is not None:
                        param_strings_for_saqc_call.append(f"{k_saqc}={v_str_repr}")

                # Print final config line
                print(
                    f"{varname}; {method}({', '.join(param_strings_for_saqc_call)})",
                    flush=True,
                )

        except Exception as e:
            sys.stderr.write(
                f"FATAL Error processing a method entry in json_to_saqc_config.py: {type(e).__name__}\n"
            )
            sys.stderr.write(
                f"Method context: {method_str_for_error}, Field context: {field_str_for_error}\n"
            )
            traceback.print_exc(file=sys.stderr)
            print(
                f"{field_str_for_error}; ERROR_PROCESSING_METHOD({method_str_for_error})",
                flush=True,
            )
            continue


if __name__ == "__main__":
    main()
