"""Tests for custom occurrence points in batch runs. Run from the repository root: python -m pytest tests"""
import io
import types
import zipfile

import pandas as pd
import pytest

import bulk_functions as bf
from occurrences import clean_occurrences, resolve_row_occurrences, stage_occurrences


def points(**cols):
    return clean_occurrences(pd.DataFrame(cols))[0]


def make_row(**changes):
    row = {
        bf.COL_TITLE: "", bf.COL_SPECIES: "Panthera onca", bf.COL_COUNTRIES: "Colombia", bf.COL_BBOX: "",
        bf.COL_BUFFER: 10, bf.COL_DISTANCE: 50, bf.COL_END: 2015, bf.COL_START: 2010,
        bf.COL_YEARS: "2000,2020", bf.COL_LC: "50,60", bf.COL_DENSITY: "50", bf.COL_NENC: "0.1",
        bf.COL_OCC_FILE: "", bf.COL_USE_GBIF: "",
    }
    return {**row, **{getattr(bf, k): v for k, v in changes.items()}}


JAGUAR = points(decimallatitude=[4.6, 4.7, 4.7, 5.0, 5.1], decimallongitude=[-74.1, -74.2, -74.2, -74.0, -73.9],
                year=[2012, 2013, 2014, 2005, 2015])
FILES = {"jaguar.csv": JAGUAR, "other.csv": JAGUAR}


def test_clean_accepts_aliases_decimal_commas_and_dates():
    df = pd.DataFrame({"Lat": ["9,95"], "Lon": ["-83,84"], "EventDate": ["2018-03-14"]})
    out, dropped = clean_occurrences(df)
    assert out.iloc[0].tolist() == [9.95, -83.84, 2018] and not any(dropped.values())


def test_clean_counts_what_it_drops_and_requires_a_year():
    df = pd.DataFrame({"decimallatitude": [95, 0, 1, 2, 3], "decimallongitude": [0, 0, 1, 2, 3],
                       "year": [2000, 2000, 1850, None, 2001]})
    out, dropped = clean_occurrences(df)
    assert len(out) == 1 and dropped == {"invalid coordinates": 2, "invalid year": 2}
    with pytest.raises(ValueError, match="year"):
        clean_occurrences(df.drop(columns="year"))


def test_resolve_filters_species_years_and_duplicates():
    both = points(decimallatitude=[1, 2, 3, 4], decimallongitude=[1, 2, 3, 4], year=[2010, 2011, 2012, 2020],
                  species=["Tapirus_bairdii", "Tapirus bairdii Gill, 1865", "Alouatta palliata", "Tapirus bairdii"])
    twin = points(decimallatitude=[1], decimallongitude=[1], year=[2015])   # repeats the first coordinate
    files = {"a.csv": both, "b.csv": twin}
    pts, dropped, _ = resolve_row_occurrences(files, ["a.csv", "b.csv"], "Tapirus bairdii", 2010, 2015)
    assert len(pts) == 2
    assert dropped == {"other species": 1, "outside year range": 1, "duplicate coordinates": 1}
    assert pts.equals(resolve_row_occurrences(files, ["b.csv", "a.csv"], "Tapirus bairdii", 2010, 2015)[0])


def test_resolve_warns_about_points_outside_the_bbox():
    _, _, notes = resolve_row_occurrences({"j": JAGUAR}, ["j"], "x", bbox=[-74.15, 4.0, -73.0, 6.0])
    assert any("outside the Bounding box" in n for n in notes)


def test_stage_is_content_hashed_and_has_the_id_column_get_pop_poly_needs(tmp_path):
    path = stage_occurrences(JAGUAR, str(tmp_path))
    assert path == stage_occurrences(JAGUAR, str(tmp_path))
    assert path != stage_occurrences(JAGUAR.iloc[:2], str(tmp_path))
    header = (tmp_path / path.lstrip("/")).read_text().splitlines()[0]
    assert header == "id\tdecimallongitude\tdecimallatitude\tyear"


def test_gbif_only_rows_are_unchanged():
    lc = bf.parse_row(make_row())
    assert lc["pipeline"] == "GBIF_LC" and lc["mode"] == "gbif" and lc["points"] is None
    assert lc["payload"] == {
        "pipeline@210": "Panthera onca", "pipeline@208": [2015.0], "pipeline@209": [2010.0],
        "pipeline@211": ["Colombia"], "pipeline@212": [], "pipeline@214": 10.0, "pipeline@215": 50.0,
        "pipeline@224": [0.1], "pipeline@225": [50.0], "pipeline@226": "Panthera onca",
        "pipeline@217": [2000, 2020], "pipeline@218": [50, 60],
    }
    assert bf.parse_row(make_row(COL_LC="TC"))["pipeline"] == "GBIF_GFW"


@pytest.mark.parametrize("use_gbif, lc, pipeline", [
    ("", "50,60", "GBIF_CSV_LC"), ("yes", "TC", "GBIF_CSV_GFW"), ("no", "50,60", "CSV_LC"), ("no", "TC", "CSV_GFW"),
])
def test_rows_with_an_occurrence_file_pick_the_matching_pipeline(use_gbif, lc, pipeline):
    row = make_row(COL_OCC_FILE="jaguar.csv", COL_USE_GBIF=use_gbif, COL_LC=lc)
    if use_gbif == "no":   # custom-only rows need neither years nor location
        row.update({bf.COL_COUNTRIES: "", bf.COL_START: "", bf.COL_END: ""})
    spec = bf.parse_row(row, FILES)
    assert spec["pipeline"] == pipeline and spec["occ_files"] == ["jaguar.csv"]
    assert len(spec["points"]) == (4 if use_gbif == "no" else 3)   # GBIF-style rows also apply the 2010-2015 window
    if use_gbif == "no":
        assert "pipeline@210" not in spec["payload"] and spec["payload"]["pipeline@211"] == []
        assert ("pipeline@232" in spec["payload"]) == (lc == "TC")


def test_year_window_applies_to_custom_points():
    spec = bf.parse_row(make_row(COL_OCC_FILE="jaguar.csv", COL_START=2013, COL_END=2015), FILES)
    assert spec["points"].year.tolist() == [2013, 2015]
    assert spec["dropped"] == {"outside year range": 2, "duplicate coordinates": 1}


def test_file_names_resolve_by_exact_path_or_unique_base_name_and_ask_when_ambiguous():
    files = {"a/x.csv": JAGUAR, "b/x.csv": JAGUAR, "c/y.csv": JAGUAR}
    assert bf.parse_row(make_row(COL_OCC_FILE="y.csv"), files)["occ_files"] == ["c/y.csv"]
    assert bf.parse_row(make_row(COL_OCC_FILE="B/X.CSV"), files)["occ_files"] == ["b/x.csv"]
    with pytest.raises(bf.RowError, match="ambiguous"):
        bf.parse_row(make_row(COL_OCC_FILE="x.csv"), files)


@pytest.mark.parametrize("changes, message", [
    ({"COL_USE_GBIF": "no"}, "is empty"),
    ({"COL_OCC_FILE": "missing.csv"}, "not in the uploaded package"),
    ({"COL_OCC_FILE": "other.csv", "COL_USE_GBIF": "maybe"}, "yes or no"),
    ({"COL_OCC_FILE": "other.csv", "COL_USE_GBIF": "no", "COL_START": 2030, "COL_END": 2031}, "no custom points left"),
])
def test_row_errors(changes, message):
    with pytest.raises(bf.RowError, match=message):
        bf.parse_row(make_row(**changes), FILES)


def test_gbif_plus_custom_falls_back_to_gbif_when_no_custom_points_remain():
    spec = bf.parse_row(make_row(COL_OCC_FILE="other.csv", COL_START=2030, COL_END=2031), FILES)
    assert spec["pipeline"] == "GBIF_LC" and spec["points"] is None and "running as GBIF only" in spec["notes"][-1]


def test_submit_stages_the_points_and_sends_their_path(tmp_path, monkeypatch):
    sent = {}
    monkeypatch.setattr(bf, "_call_biab_pipeline", lambda name, data: sent.update(name=name, data=data) or {"runId": "r1"})
    monkeypatch.setattr(bf.st, "session_state", types.SimpleNamespace(biab_dir=str(tmp_path)))
    for occ, name, key in [("", "GBIF_LC", None), ("other.csv", "GBIF_CSV_LC", "pipeline@236")]:
        assert bf.submit_spec(bf.parse_row(make_row(COL_OCC_FILE=occ), FILES)) == "r1"
        assert sent["name"] == name
        if key:
            assert (tmp_path / sent["data"][key].lstrip("/")).exists()
        else:
            assert not any(k in sent["data"] for k in bf.OBS_PATH_KEY.values())


def build_zip(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, body in members.items():
            zf.writestr(name, body)
    return buf.getvalue()


GUIDE = f"Species,{bf.COL_BUFFER},{bf.COL_DISTANCE}\nPanthera onca,10,50\n"
OCC = "decimallatitude,decimallongitude,year\n4.6,-74.1,2012\n"


def test_load_package_finds_the_guide_by_columns_and_skips_junk():
    pkg = bf.load_package(build_zip({
        "run.csv": GUIDE, "field/jaguar.csv": OCC, "__MACOSX/._run.csv": "x", ".DS_Store": "x",
        "notes.pdf": "x", "latin1.csv": "Lat;Lon;Year\n4,6;-74,1;2012\n".encode("cp1252"),
    }))
    assert {bf.COL_OCC_FILE, bf.COL_USE_GBIF} <= set(pkg.table.columns)
    assert sorted(pkg.files) == ["field/jaguar.csv", "latin1.csv"] and list(pkg.raw) == sorted(pkg.files)
    assert len(pkg.notes) == 1 and "notes.pdf" in pkg.notes[0]


@pytest.mark.parametrize("members", [{"a.csv": OCC}, {"a.csv": GUIDE, "b.csv": GUIDE}])
def test_load_package_needs_exactly_one_batch_table(members):
    with pytest.raises(ValueError, match="exactly one batch table"):
        bf.load_package(build_zip(members))


def test_load_package_rejects_non_zip_and_flags_files_without_a_year():
    with pytest.raises(ValueError, match="not a valid ZIP"):
        bf.load_package(b"nope")
    pkg = bf.load_package(build_zip({"run.csv": GUIDE, "bad.csv": "decimallatitude,decimallongitude\n1,2\n"}))
    assert not pkg.files and "bad.csv" in pkg.notes[0] and "year" in pkg.notes[0]


def test_autofill_matches_by_species_column_or_file_name():
    files = {"multi.csv": points(decimallatitude=[1], decimallongitude=[1], year=[2000], species=["Tapirus bairdii"]),
             "Ateles_geoffroyi.csv": points(decimallatitude=[2], decimallongitude=[2], year=[2000])}
    table = pd.DataFrame({bf.COL_SPECIES: ["Tapirus bairdii", "Ateles geoffroyi", "Panthera onca", "Tapirus bairdii"],
                          bf.COL_OCC_FILE: ["", "", "", "keep.csv"]})
    out = bf.autofill_occurrence_files(table, files)[bf.COL_OCC_FILE].tolist()
    assert out == ["multi.csv", "Ateles_geoffroyi.csv", "", "keep.csv"]
