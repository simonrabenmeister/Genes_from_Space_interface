"""Helpers for batch (multi-species) runs against the combined GBIF_LC / GBIF_GFW pipelines
and their custom-occurrence variants (GBIF_CSV_*, CSV_*)."""
import io
import re
import time
import zipfile
from collections import namedtuple

import requests
import streamlit as st

from functions import BiaBError, _call_biab_pipeline
from logging_config import get_logger
from occurrences import (
    clean_occurrences, describe_dropped, read_occurrence_bytes, resolve_row_occurrences,
    species_key, stage_occurrences,
)

logger = get_logger(__name__)

# ============================================================
# Non-blocking polling primitives
# ============================================================

# Job states BiaB reports; anything else is treated as still in progress.
TERMINAL_OK = {"completed"}
TERMINAL_FAIL = {"failed", "error", "cancelled"}


def _api(path):
    return f"{st.session_state.api_link}{path}"


def check_status(run_id):
    """Single non-blocking status poll; returns a status string, never raises."""
    try:
        history = requests.get(_api("api/history"), timeout=30).json()
    except requests.exceptions.RequestException as e:
        logger.warning("check_status: could not reach BiaB for %s: %s", run_id, e)
        return "unreachable"
    except Exception as e:
        logger.warning("check_status: invalid history for %s: %s", run_id, e)
        return "unknown"

    match = next((entry for entry in history if entry.get("runId") == run_id), None)
    if match is None:
        return "missing"
    return match.get("status", "unknown")


def is_terminal(status):
    return status in TERMINAL_OK or status in TERMINAL_FAIL


def fetch_outputs(run_id):
    """Fetch outputs for a completed job. Raises BiaBError on failure."""
    try:
        return requests.get(_api(f"api/{run_id}/outputs"), timeout=60).json()
    except requests.exceptions.RequestException as e:
        logger.exception("fetch_outputs: connection error for %s", run_id)
        raise BiaBError(
            source="connection",
            message="Connection error — could not retrieve pipeline outputs",
            detail=str(e),
        )
    except Exception as e:
        logger.exception("fetch_outputs: invalid outputs for %s", run_id)
        raise BiaBError(
            source="server",
            message="Server error (Bon-in-a-Box) — pipeline outputs returned invalid data",
            detail=str(e),
        )


def wait_for_output(run_id, poll_delay=2):
    """Blocking equivalent of the old get_output, composed from the primitives."""
    status = check_status(run_id)
    while not is_terminal(status):
        time.sleep(poll_delay)
        status = check_status(run_id)
    if status in TERMINAL_OK:
        return fetch_outputs(run_id)
    raise BiaBError(
        source="pipeline",
        message=f"Pipeline error (Bon-in-a-Box) — job ended with status: {status}",
        detail=f"runId: {run_id}",
    )


def find_output(outputs, suffix):
    """Return the first output whose key ends with the given handle (e.g. '|ne500')."""
    if not isinstance(outputs, dict):
        return None
    return next((v for k, v in outputs.items() if k.endswith(suffix)), None)


# ============================================================
# Combined end-to-end pipelines
# ============================================================

def GBIF_LC(data):
    return _call_biab_pipeline("GBIF_LC", data)


def GBIF_GFW(data):
    return _call_biab_pipeline("GBIF_GFW", data)


# ============================================================
# CSV row parsing → @208…@226 payloads
# ============================================================

DELIM = ","  # in-cell list separator; multi-value cells must be quoted in the CSV
TREE_COVER_FLAG = "TC"

COL_TITLE = "Title of the run"
COL_SPECIES = "Species"
COL_COUNTRIES = "Countries list"
COL_BBOX = "Bounding box"
COL_BUFFER = "Size of buffer"
COL_DISTANCE = "Distance between populations"
COL_END = "End year"
COL_START = "Start year"
COL_YEARS = "Years of interest"
COL_LC = "Landcover classes"
COL_DENSITY = "Population density"
COL_NENC = "Ne:Nc ratio estimate"
COL_OCC_FILE = "Occurrence file"
COL_USE_GBIF = "Use GBIF data"

TREE_COVER_YEARS = [2000, 2005, 2010, 2015, 2020]   # fixed inside GBIF_GFW; CSV_GFW takes them as an input
SOURCE_LABEL = {"gbif": "GBIF", "both": "GBIF + custom", "custom": "Custom only"}
# Input that receives the path of the staged occurrence file, per pipeline.
OBS_PATH_KEY = {
    "CSV_LC": "GenesFromSpace>ToolComponents>Interface>get_polygon.json@206|pipeline@201",
    "CSV_GFW": "pipeline@234",
    "GBIF_CSV_LC": "pipeline@236",
    "GBIF_CSV_GFW": "pipeline@236",
}


class RowError(Exception):
    """Raised when a CSV row fails validation; message is user-facing."""


def _clean(value):
    if value is None:
        return ""
    if isinstance(value, float) and value != value:  # NaN is never equal to itself
        return ""
    return str(value).strip()


def _req_num(row, col):
    raw = _clean(row.get(col))
    if raw == "":
        raise RowError(f"'{col}' is required")
    try:
        return float(raw)
    except ValueError:
        raise RowError(f"'{col}' must be a number, got '{raw}'")


def _cell_list(row, col):
    raw = _clean(row.get(col))
    return [p.strip() for p in raw.split(DELIM) if p.strip()] if raw else []


def _int_list(row, col):
    out = []
    for part in _cell_list(row, col):
        try:
            out.append(int(float(part)))
        except ValueError:
            raise RowError(f"'{col}' must be integers, got '{part}'")
    return out


def _float_list(row, col):
    out = []
    for part in _cell_list(row, col):
        try:
            out.append(float(part))
        except ValueError:
            raise RowError(f"'{col}' must be numbers, got '{part}'")
    if not out:
        raise RowError(f"'{col}' is required")
    return out


def _opt_num(row, col):
    """Optional number: None if empty, RowError if present but invalid."""
    if _clean(row.get(col)) == "":
        return None
    return _req_num(row, col)


def _yes_no(value):
    raw = _clean(value).lower()
    if raw in ("", "yes", "y", "true", "1"):
        return True
    if raw in ("no", "n", "false", "0"):
        return False
    raise RowError(f"'{COL_USE_GBIF}' must be yes or no, got '{value}'")


def _find_files(names, files):
    """Map file names typed in the table to package files (exact path, else unique base name; case-insensitive)."""
    found = []
    for name in names:
        if not files:
            raise RowError(f"'{name}': no occurrence files loaded, upload a ZIP package")
        want = name.replace("\\", "/").lstrip("./").lower()
        hits = [k for k in files if k.lower() == want] or [k for k in files if k.lower().rsplit("/", 1)[-1] == want]
        if not hits:
            raise RowError(f"occurrence file '{name}' is not in the uploaded package")
        if len(hits) > 1:
            raise RowError(f"'{name}' is ambiguous, use the full path: {', '.join(sorted(hits))}")
        if hits[0] not in found:
            found.append(hits[0])
    return found


def parse_row(row, files=None):
    """Turn one CSV row (dict) into a spec: pipeline, payload, title, species and the custom points to stage.

    `files` maps occurrence-file name -> cleaned table (see load_package).
    """
    species = _clean(row.get(COL_SPECIES))
    if not species:
        raise RowError(f"'{COL_SPECIES}' is required")

    names = _find_files(_cell_list(row, COL_OCC_FILE), files or {})
    use_gbif = _yes_no(row.get(COL_USE_GBIF))
    if not names and not use_gbif:
        raise RowError(f"'{COL_USE_GBIF}' is 'no' but '{COL_OCC_FILE}' is empty")
    mode = "gbif" if not names else "both" if use_gbif else "custom"
    gbif_query = mode != "custom"   # years and location only drive the GBIF query

    if gbif_query:
        start_year = _req_num(row, COL_START)
        end_year = _req_num(row, COL_END)
    else:
        start_year = _opt_num(row, COL_START)
        end_year = _opt_num(row, COL_END)
    if start_year is not None and end_year is not None and start_year > end_year:
        raise RowError(f"'{COL_START}' must not exceed '{COL_END}'")

    # Location: require either a countries list or a 4-value bounding box.
    countries = _cell_list(row, COL_COUNTRIES)
    bbox_parts = _cell_list(row, COL_BBOX)
    if gbif_query and not countries and not bbox_parts:
        raise RowError(f"provide either '{COL_COUNTRIES}' or '{COL_BBOX}'")
    bbox = []
    if bbox_parts:
        if len(bbox_parts) != 4:
            raise RowError(f"'{COL_BBOX}' needs 4 values: minLon,minLat,maxLon,maxLat")
        try:
            bbox = [float(x) for x in bbox_parts]
        except ValueError:
            raise RowError(f"'{COL_BBOX}' values must be numbers")

    buffer = _req_num(row, COL_BUFFER)
    distance = _req_num(row, COL_DISTANCE)
    if buffer <= 0 or distance <= 0:
        raise RowError(f"'{COL_BUFFER}' and '{COL_DISTANCE}' must be positive")

    ne_nc = _float_list(row, COL_NENC)
    density = _float_list(row, COL_DENSITY)
    title = _clean(row.get(COL_TITLE)) or species

    points, dropped, notes = None, {}, []
    if names:
        points, dropped, notes = resolve_row_occurrences(files, names, species, start_year, end_year, bbox)
        if points.empty:
            why = describe_dropped(dropped)
            if mode == "custom":
                raise RowError("no custom points left for this species and year range" + (f" (dropped: {why})" if why else ""))
            notes.append("no custom points left, running as GBIF only")
            mode, points = "gbif", None

    if gbif_query:
        payload = {
            "pipeline@210": species,
            "pipeline@208": [end_year],
            "pipeline@209": [start_year],
            "pipeline@211": countries,
            "pipeline@212": bbox,
            "pipeline@214": buffer,
            "pipeline@215": distance,
            "pipeline@224": ne_nc,
            "pipeline@225": density,
            "pipeline@226": title,
        }
    else:
        payload = {
            "pipeline@211": [],   # countries only matter for the GBIF query
            "pipeline@214": buffer,
            "pipeline@215": distance,
            "pipeline@224": ne_nc,
            "pipeline@225": density,
            "pipeline@226": title,
        }

    prefix = {"gbif": "GBIF", "both": "GBIF_CSV", "custom": "CSV"}[mode]
    is_tree_cover = _clean(row.get(COL_LC)).upper() == TREE_COVER_FLAG
    if is_tree_cover:
        pipeline = f"{prefix}_GFW"
        if mode == "custom":
            payload["pipeline@232"] = TREE_COVER_YEARS
    else:
        years = _int_list(row, COL_YEARS)
        lc_classes = _int_list(row, COL_LC)
        if not years:
            raise RowError(f"'{COL_YEARS}' is required for land cover")
        if not lc_classes:
            raise RowError(f"'{COL_LC}' must be integer ESA codes (or 'TC' for tree cover)")
        payload["pipeline@217"] = years
        payload["pipeline@218"] = lc_classes
        pipeline = f"{prefix}_LC"

    return {"pipeline": pipeline, "payload": payload, "title": title, "species": species,
            "mode": mode, "occ_files": names, "points": points, "dropped": dropped, "notes": notes}


def parse_rows(df, files=None):
    """Parse a DataFrame of rows; returns (specs, errors) as index-keyed lists."""
    specs, errors = [], []
    for i, row in df.iterrows():
        try:
            specs.append((i, parse_row(row.to_dict(), files)))
        except RowError as e:
            errors.append((i, str(e)))
    return specs, errors


# ============================================================
# Batch packages: a ZIP with the batch table + occurrence files
# ============================================================

MAX_ZIP_MEMBERS = 200
MAX_ZIP_BYTES = 200 * 1024 * 1024   # uncompressed
TABLE_EXTENSIONS = (".csv", ".tsv", ".txt")

Package = namedtuple("Package", "table files raw dropped notes")


def normalise_table(df):
    """Strip header whitespace and make sure the optional occurrence columns exist."""
    df = df.rename(columns=lambda c: str(c).strip())
    for col in (COL_OCC_FILE, COL_USE_GBIF):
        if col not in df.columns:
            df[col] = ""
    return df


def load_package(data):
    """Unpack a ZIP into the batch table and the cleaned occurrence tables; raises ValueError if unusable.

    Members are only read into memory, never extracted to disk, so archive paths cannot escape anywhere.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise ValueError("not a valid ZIP file")
    raw, notes = {}, []
    with zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        if len(members) > MAX_ZIP_MEMBERS or sum(m.file_size for m in members) > MAX_ZIP_BYTES:
            raise ValueError(f"package too large (max {MAX_ZIP_MEMBERS} files, {MAX_ZIP_BYTES >> 20} MB uncompressed)")
        for m in members:
            name = m.filename.replace("\\", "/").lstrip("/")
            parts = name.split("/")
            if parts[0] == "__MACOSX" or any(p.startswith(".") for p in parts):
                continue
            if not name.lower().endswith(TABLE_EXTENSIONS) or DELIM in name:
                notes.append(f"Ignored '{name}': only .csv/.tsv/.txt files without commas in their name are used")
                continue
            raw[name] = zf.read(m)

    tables = {}
    for name, body in raw.items():
        try:
            tables[name] = read_occurrence_bytes(body)
        except Exception as e:
            notes.append(f"Ignored '{name}': could not be read ({e})")

    # The batch table is the only member with the run-parameter columns; the rest are occurrence files.
    guide_cols = {COL_BUFFER, COL_DISTANCE}
    guides = [n for n, t in tables.items() if guide_cols <= {str(c).strip() for c in t.columns}]
    if len(guides) != 1:
        raise ValueError(
            f"expected exactly one batch table (columns '{COL_BUFFER}' and '{COL_DISTANCE}'), found {len(guides)}"
            + (f": {', '.join(guides)}" if guides else "")
        )
    table = normalise_table(tables.pop(guides[0]))

    files, dropped = {}, {}
    for name, t in tables.items():
        try:
            files[name], dropped[name] = clean_occurrences(t)
        except ValueError as e:
            notes.append(f"Ignored '{name}': {e}")
    return Package(table, files, {n: raw[n] for n in files}, dropped, notes)


def autofill_occurrence_files(table, files):
    """Pre-fill blank 'Occurrence file' cells with the files that hold the row's species.

    A file matches through its 'species' column or, without one, through its file name.
    """
    in_file = {
        name: set(df["species_key"].dropna().unique()) if "species_key" in df.columns else set()
        for name, df in files.items()
    }
    for i, row in table.iterrows():
        species = _clean(row.get(COL_SPECIES))
        if not species or _clean(row.get(COL_OCC_FILE)):
            continue
        want = species_key(species)
        hits = [
            name for name in files
            if want in in_file[name]
            or (not in_file[name] and species_key(re.sub(r"\.\w+$", "", name.rsplit("/", 1)[-1])) == want)
        ]
        if hits:
            table.at[i, COL_OCC_FILE] = f"{DELIM} ".join(hits)
    return table


def build_input_zip(table, raw):
    """The edited batch table plus the original occurrence files, ready to be uploaded again."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("genes_from_space_input.csv", table.to_csv(index=False))
        for name, body in raw.items():
            zf.writestr(name, body)
    return buf.getvalue()


def points_label(spec):
    """Short text for the job table: how many custom points a run uses, plus any warnings."""
    used = [f"{0 if spec['points'] is None else len(spec['points'])} used"] if spec["occ_files"] else []
    return "; ".join(used + spec["notes"])


# ============================================================
# Orchestration
# ============================================================

def _run_id_of(response):
    if isinstance(response, dict) and "runId" in response:
        return response["runId"]
    if isinstance(response, str):
        return response
    raise BiaBError(
        source="server",
        message="Server error (Bon-in-a-Box) — unexpected pipeline response",
        detail=str(response),
    )


def submit_spec(spec):
    """POST a parsed spec to its pipeline; returns the runId (non-blocking)."""
    payload = dict(spec["payload"])
    if spec.get("points") is not None:
        path = stage_occurrences(spec["points"], st.session_state.biab_dir)
        payload[OBS_PATH_KEY[spec["pipeline"]]] = path
        logger.info("staged %d custom point(s) for '%s' as %s", len(spec["points"]), spec["species"], path)
    return _run_id_of(_call_biab_pipeline(spec["pipeline"], payload))


def run_one_species(spec):
    """Blocking submit + poll; returns the pipeline outputs dict."""
    return wait_for_output(submit_spec(spec))
