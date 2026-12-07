"""Custom occurrence points for batch runs: reading, cleaning, per-row selection and staging for BiaB.

Pure pandas/stdlib on purpose (no Streamlit or BiaB imports) so it can be unit-tested directly.
"""
import csv
import hashlib
import io
import os
import re
import uuid
from datetime import date

import pandas as pd

MIN_YEAR = 1900         # same lower bound as the GBIF filter in GBIF_obs.R
MAX_POINTS = 20_000     # get_pop_poly.R builds an n x n distance matrix
WIDE_EXTENT_DEG = 30    # habitat rasters are cropped to the extent of the points
STAGING_DIR = "/userdata/interface_occurrences"   # path as seen from inside the BiaB containers
POINT_COLUMNS = ["decimallatitude", "decimallongitude", "year"]

# Accepted header spellings (compared lower-case, without spaces/underscores/hyphens), in priority order.
_ALIASES = {
    "decimallatitude": ("decimallatitude", "latitude", "lat"),
    "decimallongitude": ("decimallongitude", "longitude", "lon", "long", "lng"),
    "year": ("year",),
    "date": ("eventdate", "date", "timestamp", "datetime"),
    "species": ("species", "scientificname", "taxon"),
}


def read_occurrence_bytes(data):
    """Read CSV/TSV bytes, detecting the delimiter from content (UTF-8, falling back to cp1252)."""
    try:
        raw = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raw = data.decode("cp1252", errors="replace")
    try:
        sep = csv.Sniffer().sniff(raw[:4096], delimiters=",\t;").delimiter
    except csv.Error:
        sep = ","  # single-column / ambiguous file
    return pd.read_csv(io.StringIO(raw), sep=sep)


def species_key(name):
    """Genus + epithet, ignoring case, underscores and authorship."""
    return " ".join(re.sub(r"[_\s]+", " ", str(name)).strip().lower().split(" ")[:2])


def describe_dropped(dropped):
    return ", ".join(f"{n} {why}" for why, n in dropped.items() if n)


def clean_occurrences(df):
    """Normalise one occurrence table to decimallatitude/decimallongitude/year (+ species if present).

    Returns (points, dropped); raises ValueError if required columns are missing.
    """
    names = {}
    for col in df.columns:
        names.setdefault(re.sub(r"[\s_\-]+", "", str(col).lower()), col)

    def pick(canonical):
        return next((names[a] for a in _ALIASES[canonical] if a in names), None)

    lat, lon, year, when, species = (pick(c) for c in ("decimallatitude", "decimallongitude", "year", "date", "species"))
    missing = [n for n, c in (("decimallatitude", lat), ("decimallongitude", lon)) if c is None]
    if year is None and when is None:
        missing.append("year (or eventdate/date)")
    if missing:
        raise ValueError("missing column(s): " + ", ".join(missing))

    def number(series):
        if not pd.api.types.is_numeric_dtype(series):
            series = series.astype(str).str.replace(",", ".", regex=False)   # decimal commas
        return pd.to_numeric(series, errors="coerce")

    if year is not None:
        years = number(df[year])
    else:
        years = pd.to_numeric(df[when].astype(str).str.extract(r"(\d{4})")[0], errors="coerce")
    out = pd.DataFrame({"decimallatitude": number(df[lat]), "decimallongitude": number(df[lon]),
                        "year": years.where(years % 1 == 0)})
    if species is not None:
        out["species"] = df[species]
        known = {s: species_key(s) for s in out["species"].dropna().unique()}   # normalise each distinct name once
        out["species_key"] = out["species"].map(known)

    good_xy = (out.decimallatitude.between(-90, 90) & out.decimallongitude.between(-180, 180)
               & ~((out.decimallatitude == 0) & (out.decimallongitude == 0)))
    good_year = out.year.between(MIN_YEAR, date.today().year)
    dropped = {"invalid coordinates": int((~good_xy).sum()), "invalid year": int((good_xy & ~good_year).sum())}
    out = out[good_xy & good_year].reset_index(drop=True)
    out["year"] = out["year"].astype("Int64")
    return out, dropped


def resolve_row_occurrences(files, names, species, start_year=None, end_year=None, bbox=()):
    """Combine a row's occurrence files into the points used for that row.

    `files` maps file name -> cleaned table. Returns (points, dropped, notes).
    """
    wanted = species_key(species)
    dropped = {"other species": 0, "outside year range": 0, "duplicate coordinates": 0}
    frames = []
    for name in names:
        df = files[name]
        if "species_key" in df.columns:
            keep = df["species_key"] == wanted
            dropped["other species"] += int((~keep).sum())
            df = df[keep]
        if len(df):
            frames.append(df[POINT_COLUMNS])
    points = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=POINT_COLUMNS)

    inside = pd.Series(True, index=points.index)
    if start_year is not None:
        inside &= points.year >= start_year
    if end_year is not None:
        inside &= points.year <= end_year
    dropped["outside year range"] = int((~inside).sum())
    points = points[inside]

    before = len(points)
    points = (points.sort_values(POINT_COLUMNS)
              .drop_duplicates(["decimallatitude", "decimallongitude"]).reset_index(drop=True))
    dropped["duplicate coordinates"] = before - len(points)
    return points, {k: v for k, v in dropped.items() if v}, _warnings(points, bbox)


def _warnings(points, bbox):
    notes = []
    if points.empty:
        return notes
    lat, lon = points.decimallatitude, points.decimallongitude
    if len(points) > MAX_POINTS:
        notes.append(f"{len(points):,} points; clustering gets slow above {MAX_POINTS:,}")
    if len(bbox) == 4:
        outside = int((~(lon.between(bbox[0], bbox[2]) & lat.between(bbox[1], bbox[3]))).sum())
        if outside:
            notes.append(f"{outside} point(s) outside the Bounding box")
    span = max(lon.max() - lon.min(), lat.max() - lat.min())
    if span > WIDE_EXTENT_DEG:
        notes.append(f"points span {span:.0f}°, so habitat rasters will be large")
    return notes


def stage_occurrences(points, biab_dir):
    """Write the points where the BiaB containers can read them; returns the path as seen inside BiaB.

    The leading 'id' column is required: get_pop_poly.R reads the table with row.names = 1.
    The file name is a content hash, so identical points reuse one file (and BiaB's run cache stays valid).
    """
    body = (points[["decimallongitude", "decimallatitude", "year"]].reset_index(drop=True)
            .to_csv(sep="\t", index_label="id", lineterminator="\n"))
    rel = f"{STAGING_DIR}/{hashlib.sha256(body.encode()).hexdigest()[:16]}.tsv"
    dest = f"{biab_dir}{rel}"
    if not os.path.exists(dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = f"{dest}.{uuid.uuid4().hex}.tmp"
        with open(tmp, "w", newline="") as fh:
            fh.write(body)
        os.replace(tmp, dest)   # atomic, so BiaB never reads a half-written file
    return rel
