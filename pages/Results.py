import streamlit as st
import matplotlib.pyplot as plt 
import folium
import rasterio
import numpy as np
from matplotlib import cm
from matplotlib.colors import Normalize
import json
import matplotlib
import pandas as pd
from streamlit_folium import st_folium# A dummy Sentinel 2 COG I had laying around
import plotly.express as px
from typing import Union
from PIL import Image

import io
import uuid
import os
import plotly.graph_objects as go
from functions import Sensitivity
from functions import get_output
from functions import BiaBError, _show_biab_error
from logging_config import log_and_show

if "sensitivity_table_df" not in st.session_state:
    st.session_state.sensitivity_table_df = None
if "output_stage" not in st.session_state:
    st.session_state.output_stage = "upload"
if "out" not in st.session_state:
    st.session_state.out = None
if "name" not in st.session_state:
    st.session_state.name = None
if "relareaplot" not in st.session_state:
    st.session_state.relareaplot = None
if "areaplot" not in st.session_state:
    st.session_state.areaplot = None
if "height" not in st.session_state:
    st.session_state.height=1000
if "geojson_data" not in st.session_state:
    st.session_state.geojson_data = None
if "properties" not in st.session_state:
    st.session_state.properties = None
if "upload" not in st.session_state:
    st.session_state.upload = False
if "rel_habitat_change_table" not in st.session_state:
    st.session_state.rel_habitat_change_table = None
if "area_table" not in st.session_state:
    st.session_state.area_table = None
if "pop_polygons" not in st.session_state:
    st.session_state.pop_polygons = None
if "NE" not in st.session_state:
    st.session_state.NE = None
if "editable_df" not in st.session_state:
    st.session_state.editable_df = None
if "NC" not in st.session_state:
    st.session_state.NC = None
if "GAIN" not in st.session_state:
    st.session_state.GAIN = None
if "LOSS" not in st.session_state:
    st.session_state.LOSS = None
if "polyinfo" not in st.session_state:
    st.session_state.polyinfo = None
if "LC_classnames" not in st.session_state:
    st.session_state.LC_classnames = None
if "default_dens" not in st.session_state:
    st.session_state.default_dens = None
if "PM_cutoff" not in st.session_state:
    st.session_state.PM_cutoff = 50
st.set_page_config(page_title="Genes from Space", page_icon="🌍", layout="wide")

# !! Hide a page
st.markdown(
    """
    <style>
    /* Hide the batch page from the sidebar nav; its URL still works */
    [data-testid="stSidebarNav"] a[href$="/Batch_Processing"] { display: none; }
    </style>
    """,
    unsafe_allow_html=True,
)

# Ensure biab_dir is available even when this page is opened directly
# (it is normally set in Input_form.py, which may not have run yet).
if "biab_dir" not in st.session_state:
    with open("directories.txt", "r") as file:
        directories = file.readlines()
    st.session_state.biab_dir = directories[0].strip()
    st.session_state.api_link = directories[2].strip()

# Ensure a session ID exists for log correlation across all pages
if "session_id" not in st.session_state:
    st.session_state.session_id = str(uuid.uuid4())[:8]

# Initialize language if not already set (prevents AttributeError on direct navigation)
if "lan" not in st.session_state:
    st.session_state.lan = "en"  # Default to English


texts = pd.read_csv("texts.csv").set_index("id")

def rtext(id):
        return texts.loc[id,st.session_state.lan].replace("\\n","\n")

st.markdown(rtext("out_ti"))


with st.sidebar:
    st.session_state.lan = st.radio("Select Language", ["en", "sp"], index=0)
    # Display the session ID for user confirmation when debugging
    st.divider()
    st.caption(
        f"**Debug Session ID:** `{st.session_state.get('session_id', 'Loading...')}`"
        )




def open_tif(tif):
    src = rasterio.open(tif)
    array = src.read()
    bounds = src.bounds
    x1, y1, x2, y2 = src.bounds
    bbox = [(bounds.bottom, bounds.left), (bounds.top, bounds.right)]
    return array, bbox



##Load Runs


def load_geojson():
    # Load the GeoJSON file
    if st.session_state.geojson is not None:
        st.session_state.upload = True
        geojson_data = json.load(st.session_state.geojson)
        st.session_state.pop_polygons = geojson_data["pop_polygons"]
        st.session_state.default_nenc = geojson_data["NE"]
        st.session_state.area_table = pd.DataFrame(geojson_data["area_table"]).reset_index(drop=True)
        st.session_state.rel_habitat_change_table  = pd.DataFrame(geojson_data["rel_habitat_change_table"]).reset_index(drop=True)
        st.session_state.editable_df = pd.DataFrame(geojson_data["editable_df"]).reset_index(drop=True)
        st.session_state.NC = geojson_data["NC"]
        st.session_state.GAIN = geojson_data["GAIN"]
        st.session_state.LOSS = geojson_data["LOSS"]
        st.session_state.properties = pd.DataFrame(geojson_data["properties"]).reset_index(drop=True)
        st.session_state.properties["habitat_area"] = st.session_state.area_table.iloc[:, -1].values
        st.session_state.upload = True
        st.session_state.LC_classnames =geojson_data["LC_class_names"]
        st.session_state.run_id = geojson_data["run_id"]



if not st.session_state.upload:
    if st.session_state.polyinfo is not None:
        st.session_state.pop_polygons = st.session_state.polyinfo["polygons"]
    st.session_state.default_nenc = 0.1
    st.session_state.default_dens = None
    
default_dens = st.session_state.default_dens
default_nenc = st.session_state.default_nenc


rel_habitat_change_table=st.session_state.rel_habitat_change_table
area_table=st.session_state.area_table

editable_df=st.session_state.editable_df
NC=st.session_state.NC
GAIN=st.session_state.GAIN
LOSS=st.session_state.LOSS
properties=st.session_state.properties
class_names=st.session_state.LC_classnames

if st.session_state.upload or st.session_state.polyinfo is not None:
    ##create LC maps
    if NC is not None:
        NCarray, NCbbox = open_tif(NC)
        GAINarray, GAINbbox = open_tif(GAIN)
        LOSSarray, LOSSbbox = open_tif(LOSS)

        NCcolor = np.zeros((NCarray.shape[1], NCarray.shape[2], 4), dtype=np.uint8)
        NCcolor[NCarray[0] == 1] = [0, 255, 0, 127]
        NCcolor[NCarray[0] == 0] = [0, 0, 0, 0]

        GAINcolor = np.zeros((GAINarray.shape[1], GAINarray.shape[2], 4), dtype=np.uint8)
        GAINcolor[GAINarray[0] == 1] = [0, 0, 255, 127]
        GAINcolor[GAINarray[0] == 0] = [0, 0, 0, 0]

        LOSScolor = np.zeros((LOSSarray.shape[1], LOSSarray.shape[2], 4), dtype=np.uint8)
        LOSScolor[LOSSarray[0] == 1] = [255, 0, 0, 127]
        LOSScolor[LOSSarray[0] == 0] = [0, 0, 0, 0]

    ##prepare polygon properties
    if st.session_state.pop_polygons is not None:
        for i, poly in enumerate(st.session_state.pop_polygons["features"]):
            if "pop_size" not in poly["properties"]:
                poly["properties"]["pop_size"] = 0
            if "effective_size" not in poly["properties"]:
                poly["properties"]["effective_size"] = 0
            if "Population_Density" not in poly["properties"]:
                poly["properties"]["Population_Density"] = 0
            if "nenc" not in poly["properties"]:
                poly["properties"]["nenc"] = 0
        # Generate a list of colors for the polygons
        colors = [matplotlib.colors.rgb2hex(c) for c in cm.rainbow(np.linspace(0, 1, len(st.session_state.pop_polygons["features"])))]
        # Assign a color to each polygon
        for i, (feature, c) in enumerate(zip(st.session_state.pop_polygons["features"], colors)):
            feature["properties"]["color"] = c
    @st.fragment
    def render_map_fragment():
        # Calculate the middle of NCbbox
        middle_lat = (NCbbox[0][0] + NCbbox[1][0]) / 2
        middle_lon = (NCbbox[0][1] + NCbbox[1][1]) / 2
        m = folium.Map(
            location=[middle_lat, middle_lon],
            zoom_start=7,
            tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Light_Gray_Base/MapServer/tile/{z}/{y}/{x}",
            attr="Esri"
        )


        # Use ImageOverlay for raster overlays
        # Save NC, GAIN, and LOSS arrays as images


        run_dir = os.path.join("temp_tiles", st.session_state.run_id)
        os.makedirs(run_dir, exist_ok=True)
        # Save the images in the run-specific directory
        Image.fromarray(NCcolor).save(os.path.join(run_dir, "NC.png"))
        Image.fromarray(GAINcolor).save(os.path.join(run_dir, "GAIN.png"))
        Image.fromarray(LOSScolor).save(os.path.join(run_dir, "LOSS.png"))


        # Add NC raster overlay
        folium.raster_layers.ImageOverlay(
            image=os.path.join(run_dir, "NC.png"),
            name="NC",
            bounds=NCbbox,
            opacity=1.0,
            zindex=1
        ).add_to(m)
        folium.raster_layers.ImageOverlay(
            image=os.path.join(run_dir, "GAIN.png"),
            name="GAIN",
            bounds=GAINbbox,
            opacity=1.0,
            zindex=1
        ).add_to(m)
        folium.raster_layers.ImageOverlay(
            image=os.path.join(run_dir, "LOSS.png"),
            name="LOSS",
            bounds=LOSSbbox,
            opacity=1.0,
            zindex=1
        ).add_to(m)

        # Add the possibility to select layers in Map
        folium.LayerControl().add_to(m)
        
        fg = folium.FeatureGroup(name="Population Polygons")
        fg.add_child(folium.GeoJson(
            st.session_state.pop_polygons,
            popup=folium.GeoJsonPopup(fields=["name", "Population_Density", "nenc", "pop_size", "effective_size"]),
            style_function=lambda x: {
                'fillOpacity': 0.4,
                'fillColor': x['properties']['color'],
                'color': x['properties']['color']
            }
        ))
        st.session_state.map = m
        # Call to render Folium map in Streamlit
        st.session_state.out = st_folium(m, use_container_width=True, pixelated=True, feature_group_to_add=fg)
    if NC is not None:
        st.markdown(rtext("out_1_ti"))
        for value in class_names:
            st.markdown(f"<li><strong>{value}</strong></li>", unsafe_allow_html=True)
        st.markdown("</ul>", unsafe_allow_html=True)
        # with st.expander(rtext("out_1_exp_ti"), expanded=False):
        #     st.image("images/LC_types.png")
        render_map_fragment()



    ## Create relative change plot
        rel_change = pd.DataFrame(rel_habitat_change_table)

        rel_change = rel_change.melt(id_vars="name", var_name="year", value_name="habitat_area")
        rel_change["year"] = rel_change["year"].str.replace("y", "").astype(int)

        # Plot using Plotly
# Determine y-axis range: at least ±20%, wider if the data needs it
        max_abs_change = rel_change["habitat_area"].abs().max()
        y_bound = max(20, max_abs_change * 1.1)  # 10% padding beyond the largest value

        rel_change_fig = px.line(
            rel_change,
            x="year",
            y="habitat_area",
            color="name",
            markers=True,
            title=rtext("out_1_plot1_ti"),
            labels={"habitat_area": rtext("out_1_plot1_yax"), "year": rtext("out_1_plot1_xax"), "name": rtext("out_1_plot1_index")},
            color_discrete_map={
                feature["properties"]["name"]: feature["properties"]["color"]
                for feature in st.session_state.pop_polygons["features"]
            }
        )
        rel_change_fig.update_yaxes(range=[-y_bound, y_bound])

    ## Create area plot
        area_df = pd.DataFrame(area_table)
        area_df = area_df.melt(id_vars=area_df.columns[0], var_name="year", value_name="area")
        area_df["year"] = area_df["year"].str.replace("y", "").astype(int)
        area_fig = px.line(
            area_df,
            x="year",
            y="area",
            color=area_df.columns[0],
            markers=True,
            title=rtext("out_1_plot2_ti"),
            labels={"area": rtext("out_1_plot2_yax"), "year": rtext("out_1_plot2_xax"), area_df.columns[0]: rtext("out_1_plot1_index")},
                    color_discrete_map={
                feature["properties"]["name"]: feature["properties"]["color"]
                for feature in st.session_state.pop_polygons["features"]
            }
        )

        plot1, plot2 = st.columns(2)
        with plot1:
            areaplot = st.plotly_chart(area_fig, use_container_width=True, on_select="rerun")
        with plot2:
            endangered_pop= rel_change[rel_change["habitat_area"] < -50]["name"].unique()
            relareaplot = st.plotly_chart(rel_change_fig, use_container_width=True, on_select="rerun")
            if len(endangered_pop)>0:
                st.error(f"Populations {endangered_pop} have experienced a habitat loss of more than 50%. This population is at high risk of extinction")

    
    
    ##Input form for population density and Ne:Nc
    if st.session_state.out is not None:
        if st.session_state.properties is None:
            properties = pd.DataFrame(
                [
                    {"Name": poly["properties"]["name"]}
                    for poly in st.session_state.pop_polygons["features"]
                ]
            )

            properties["Population_Density"] = [0] * len(properties)
            properties["nenc"] = [default_nenc] * len(properties)
            properties["pop_size"] = [0] * len(properties)
            properties["effective_size"] = [default_dens] * len(properties)
            properties["habitat_area"] = area_table.iloc[:, 1].values
            
            properties = properties.assign(Population_Density=st.session_state.default_dens)
            if st.session_state.default_dens is None:
                properties = properties.assign(pop_size=None)
                properties = properties.assign(effective_size=None)
            else:
                properties = properties.assign(pop_size=np.round(area_table.iloc[:, 1].values * np.array(st.session_state.default_dens)))
                properties = properties.assign(effective_size=np.round(area_table.iloc[:, -1].values * np.array(st.session_state.default_dens) * np.array(default_nenc)))
            st.session_state.properties = properties
        
  
        subcol1, subcol2 = st.columns(2)

        if st.session_state.properties is not None and st.session_state.default_nenc is not None:
            st.session_state.properties["Population_Density"] = st.session_state.properties["Population_Density"].astype(float)

            with subcol1:
                st.markdown(rtext("out_3_ti"))
                st.markdown(rtext("out_3_te"))
                
                ##Make the dataframe adaptable
                def adapt_df(new_df: Union[pd.DataFrame, None] = None):
                    if new_df is not None:
                        if new_df.equals(st.session_state.properties):
                            return
                        old_df = st.session_state.properties
                        st.session_state.properties = new_df
                        df = st.session_state.properties

                        for i, row in df.iterrows():
                            pop_size_changed = not np.isclose(
                                old_df.at[i, "pop_size"] or 0,
                                row["pop_size"] or 0,
                                atol=1,
                                equal_nan=True
                            )
                            density_changed = not np.isclose(
                                old_df.at[i, "Population_Density"] or 0,
                                row["Population_Density"] or 0,
                                equal_nan=True
                            )

                            if pop_size_changed and not density_changed:
                                # User edited pop_size → back-calculate Population_Density
                                area = area_table.iloc[int(i), 1]
                                if area and row["pop_size"] is not None and not pd.isna(row["pop_size"]):
                                    df.at[i, "Population_Density"] = row["pop_size"] / area
                                else:
                                    df.at[i, "Population_Density"] = None
                            else:
                                # User edited Population_Density (or neither changed) → calculate pop_size
                                calculated_pop_size = row["Population_Density"] * area_table.iloc[int(i), 1] \
                                    if row["Population_Density"] is not None else None

                                if calculated_pop_size is not None and not np.isnan(calculated_pop_size):
                                    df.at[i, "pop_size"] = round(calculated_pop_size)
                                else:
                                    df.at[i, "pop_size"] = None

                            # Recalculate effective_size from final pop_size
                            if not pd.isna(df.at[i, "pop_size"]) and not pd.isna(row["nenc"]):
                                calculated_effective_size = (
                                    df.at[i, "Population_Density"]
                                    * area_table.iloc[int(i), -1]
                                    * row["nenc"]
                                )
                                df.at[i, "effective_size"] = round(calculated_effective_size) \
                                    if not np.isnan(calculated_effective_size) else None
                            else:
                                df.at[i, "effective_size"] = None

                        st.session_state.properties = df
                        
                        
                        st.rerun()
            


                st.markdown("<div style='margin-top: 20px;'></div>", unsafe_allow_html=True)
                editable_df = st.data_editor(
                    st.session_state.properties,
                    key="data",
                    column_config={
                    "effective_size": st.column_config.Column(disabled=True),
                    "nenc": st.column_config.Column(disabled=True),
                    "habitat_area": st.column_config.Column(disabled=True)
                    },

                )
                properties= st.session_state.properties
                for i, poly in enumerate(st.session_state.pop_polygons["features"]):
                    if properties["Population_Density"].iloc[i] is None:
                        poly["properties"]["Population_Density"] = None
                    else:
                        poly["properties"]["Population_Density"] = float(properties["Population_Density"].iloc[i])
                    poly["properties"]["nenc"] = float(properties["nenc"].iloc[i])
                    if properties["pop_size"].iloc[i] is not None:
                        poly["properties"]["pop_size"] = int(properties["pop_size"].iloc[i]) if not pd.isna(properties["pop_size"].iloc[i]) else None
                    if properties["effective_size"].iloc[i] is not None:
                        poly["properties"]["effective_size"] = int(properties["effective_size"].iloc[i]) if not pd.isna(properties["effective_size"].iloc[i]) else None
                    st.session_state.properties = properties
                adapt_df(editable_df)

                with st.form(key='density', enter_to_submit=False):
                    default_dens = st.number_input(
                        "Default density (ind/km²)", 
                        min_value=0.0, 
                        step=0.01, 

                        key="pop_density"
                    )
                    default_nenc = st.number_input(
                        "Default Ne:Nc ratio",
                        value=st.session_state.default_nenc,
                        min_value=0.0, 
                        step=0.01, 
                        key="nenc"
                    )
                    if st.form_submit_button("Apply to all populations"):
                        st.session_state.default_dens = default_dens
                        st.session_state.properties = st.session_state.properties.assign(Population_Density=st.session_state.default_dens)
                        st.session_state.properties = st.session_state.properties.assign(
                            pop_size=np.round(area_table.iloc[:, 1].values * np.array(st.session_state.default_dens))
                        )
                        st.session_state.properties = st.session_state.properties.assign(
                            effective_size=np.round(
                                st.session_state.properties["pop_size"] / area_table.iloc[:, 1] * area_table.iloc[:, -1] * np.array(st.session_state.properties["nenc"])
                            )
                        )
                        st.rerun()


## Create NE plot
            with subcol2:
                if st.session_state.properties["pop_size"].notnull().all():
                    NE = area_table.copy()
                    for i in range(0, len(NE)):
                        ratio = st.session_state.properties["pop_size"].iloc[i] / area_table.iloc[int(i), 1] * st.session_state.properties["nenc"].iloc[i]
                        NE.iloc[i, 1:] = NE.iloc[int(i), 1:] * ratio

                    st.session_state.NE = NE

                    if "NE" in st.session_state:
                        NE = st.session_state.NE
                        ne_df_long = NE.melt(id_vars=NE.columns[0], var_name="year", value_name="NE")
                        ne_df_long["year"] = ne_df_long["year"].str.replace("y", "").astype(int)

                        # Plot using Plotly
                        ne_fig = px.line(
                            ne_df_long,
                            x="year",
                            y="NE",
                            color=NE.columns[0],
                            markers=True,
                            title="Effective Population Size (Ne) Over Time",
                            labels={"NE": "Effective Population Size (Ne)", "year": "Year", NE.columns[0]: "Category"},
                            color_discrete_map={
                                feature["properties"]["name"]: feature["properties"]["color"]
                                for feature in st.session_state.pop_polygons["features"]
                            }
                        )

                        # Add a black, striped horizontal line at popsize=500
                        ne_fig.add_hline(
                            y=500,
                            line_dash="dash",
                            line_color="black",
                            annotation_text="Ne>500",
                            annotation_position="top left"
                        )

                        # Display the plot in Streamlit

                        ne_plot = st.plotly_chart(ne_fig, use_container_width=True)


                                                
                                                
                        if "Tree cover" in class_names:
                            pixel_threshold=0.03*0.03*30
                        else:
                            pixel_threshold=0.3*0.3*3
                        

                        # now the calculation always sees the up-to-date cutoff
                        ne_greater_500 = (st.session_state.properties["effective_size"] > 500).sum()
                        ratio_ne_greater_500 = ne_greater_500 / len(st.session_state.properties)

                        start_pop = st.session_state.properties["pop_size"] * st.session_state.properties["nenc"]
                        end_pop = st.session_state.properties["effective_size"]

                        pop_total = len(start_pop)
                        pop_above = start_pop >= 500
                        end_pop_bellow = end_pop < st.session_state.PM_cutoff
                        end_pop_bellow_raw = end_pop == 0
                        end_pop_bellow_pixel = st.session_state.properties["habitat_area"] < pixel_threshold

                        pop_above_count = int(pop_above.sum())
                        end_pop_bellow_count = int(end_pop_bellow.sum())
                        end_pop_bellow_raw_count = int(end_pop_bellow_raw.sum())
                        end_pop_bellow_pixel_count = int(end_pop_bellow_pixel.sum())
                        PM_table = pd.DataFrame(
                            {"Value": [pop_total, pop_above_count, end_pop_bellow_count, end_pop_bellow_pixel_count]},
                            index=["total populations", "starting populations with Ne>500", "at risk populations (Ne drop bellow {:.0f})".format(st.session_state.PM_cutoff), "populations with insufficient habitat area"]
                        )

                        st.markdown("### Estimated GBF genetic diversity indicators")
                        st.markdown("**Ne>500:**   \n   {:.2f}".format(ratio_ne_greater_500))
                        if "Tree cover" in class_names:
                            st.markdown(rtext("out_4_tev1"))
                        else:
                            st.markdown(rtext("out_4_tev2"))
                        st.dataframe(PM_table, use_container_width=False)
                        st.slider("PM Threshold", 0, 100, key="PMcutoff", on_change=lambda: setattr(st.session_state, "PM_cutoff", st.session_state.PMcutoff))


                    geojson_data = json.dumps({
                        "pop_polygons": st.session_state.pop_polygons,
                        "NE": default_nenc,
                        "area_table": area_table.to_dict(),
                        "rel_habitat_change_table": rel_habitat_change_table.to_dict(),
                        "editable_df": editable_df.to_dict(),
                        "NC": NC,
                        "GAIN": GAIN,
                        "LOSS": LOSS,
                        "properties": st.session_state.properties.to_dict(),
                        "LC_class_names": st.session_state.LC_classnames,
                        "run_id": st.session_state.run_id 


                    })
                    st.markdown("##### Download The Run as a GeoJSON file")
                    st.markdown("You can download your Run as a GeoJSON file. This file contains all the relevant Data to reconstruct the Output. You can upload this file or previously generated files in the below section to reconstruct the results.")
                    st.download_button(
                    label="Download GeoJSON",
                    data=geojson_data,
                    file_name="data.geojson",
                    mime="application/geo+json",
                    icon=":material/download:",
                )
if st.session_state.NC is None:
    st.markdown("You can upload a previously generated GeoJSON file to reconstruct the results. This file contains all the relevant Data to reconstruct the Output.")
    uploaded_file = st.file_uploader("Upload a GeoJSON file", type=["geojson"], key="geojson", on_change=lambda: load_geojson())
## advance functionalities form

#             with st.expander("Advanced functionalities (beta)", expanded=False):
                    
#                     with st.form(key='polygon', enter_to_submit=False):
#                         default_nenc = st.number_input(
#                         rtext("out_2_plac"), 
#                         placeholder="for example: 0.1",
#                         min_value=0.0, 
#                         max_value=1.0, 
#                         step=0.01, 
#                         value=st.session_state.default_nenc,

#                         key="nenc"
#                         )
#                         st.markdown(rtext("out_2_exp_ti"))
#                         st.markdown(rtext("out_2_exp_te"))

#                         if st.form_submit_button(rtext("submit") ):
#                             st.session_state.default_nenc = default_nenc
#                             st.session_state.properties = st.session_state.properties.assign(nenc=st.session_state.default_nenc)
#                             st.rerun()

#                     st.markdown("##### PM cutoff vaue")

#                     PM_cutoff=st.slider("PM cutoff", 0, 100, ne_greater_500, key="PMcutoff")
#                     end_pop = st.session_state.properties["effective_size"][st.session_state.properties["effective_size"] > PM_cutoff]
#                     start_pop=area_table.iloc[:,1]* st.session_state.properties["pop_size"] / area_table.iloc[:, 1] * st.session_state.properties["nenc"]
                    
#                     pop_above= [start_pop >= PM_cutoff][0]
#                     end_pop_above=end_pop[pop_above]>=PM_cutoff
#                     PM_indicator =  end_pop_above.count()/pop_above.sum()
#                     st.markdown("### Genetic diversity Indicators")
#                     st.markdown(
#                         "**NE>500:** {:.2f}".format(ratio_ne_greater_500)
#                     )
#                     st.markdown(
#                         "**PM:** {:.2f}".format(PM_indicator)
#                     )
            
# ### Sensotivity Analysis form

#             with st.expander("Output sensitivity testing", expanded=False):
#                     st.markdown("#### Sensitivity Analysis Report")
#                     if "buffer_uncertainty" not in st.session_state:
#                         st.session_state.buffer_uncertainty=None
#                     if "distance_uncertainty" not in st.session_state:
#                         st.session_state.distance_uncertainty=None  
#                     if "density_uncertainty" not in st.session_state:
#                         st.session_state.density_uncertainty=None
#                     if "nenc_uncertainty" not in st.session_state:
#                         st.session_state.nenc_uncertainty=None
#                     st.write(f"your provided Buffer is:{st.session_state.buffer} Km")
#                     st.session_state.buffer_uncertainty=st.number_input(
#                         "Buffer Uncertainty (Km)", 
#                         min_value=0.0, 
#                         step=0.1, 
#                         value=st.session_state.buffer_uncertainty,
#                         key="buffer_uncertainty_input"
#                     )
#                     st.write(f"your provided distance is:{st.session_state.distance} Km")
#                     st.session_state.distance_uncertainty=st.number_input(
#                         "Distance Uncertainty (Km)", 
#                         min_value=0.0, 
#                         step=0.1, 
#                         value=st.session_state.distance_uncertainty,
#                         key="distance_uncertainty_input"
#                     )
#                     st.write(f"your provided default density is:{st.session_state.default_dens} individuals/Km²")
#                     st.session_state.density_uncertainty=st.number_input(
#                         "Density Uncertainty (individuals/Km²)", 
#                         min_value=0.0, 
#                         step=0.1, 
#                         value=st.session_state.density_uncertainty,
#                         key="density_uncertainty_input"
#                     )
#                     st.write(f"your provided Ne:Nc is:{st.session_state.default_nenc}")
#                     st.session_state.nenc_uncertainty=st.number_input(
#                         "Ne:Nc Uncertainty", 
#                         min_value=0.0, 
#                         step=0.01, 
#                         value=st.session_state.nenc_uncertainty,
#                         key="nenc_uncertainty_input"
#                     )

#                     if st.button("Generate Sensitivity Analysis Table"):
#                         data={
#                             "pipeline@1": st.session_state.buffer,#Buffer
#                             "pipeline@2": st.session_state.buffer_uncertainty,#buffer uncertainty
#                             "pipeline@3": st.session_state.distance,#Distance
#                             "pipeline@4": st.session_state.distance_uncertainty,#distance uncertainty
#                             "pipeline@5": st.session_state.default_dens,#User Density
#                             "pipeline@6": st.session_state.density_uncertainty,#density uncertainty
#                             "pipeline@7": st.session_state.default_nenc,#User Ne:Nc
#                             "pipeline@8": st.session_state.nenc_uncertainty,#Ne:Nc uncertainty
#                         }
#                         try:
#                             sensitivity= Sensitivity(data)
#                             sensitivity_table=get_output(sensitivity.text)["GFS_IndicatorsTool>sensitivity.yml@0"]
#                             st.session_state.sensitivity_table_df = pd.read_csv(
#                                 f"{st.session_state.biab_dir}/output/{sensitivity_table}/sensitivity_table.tsv",
#                                 sep="\t",
#                                 index_col=0
#                             )
#                             st.session_state.sensitivity_table_df = st.session_state.sensitivity_table_df.iloc[:, [0, 3, 4, 7]]
                        
#                             if st.session_state.sensitivity_table_df is not None:
#                                 st.write("### Sensitivity Analysis Table")
#                                 st.dataframe(st.session_state.sensitivity_table_df)
#                         except BiaBError as e:
#                             _show_biab_error(e)
#                         except Exception as e:
#                             log_and_show(f"Error generating sensitivity table: {e}", exc_info=True)
                    







#     # if st.button("Generate PDF Report"):
#     #     pdf = FPDF()
#     #     pdf.set_auto_page_break(auto=True, margin=15)
#     #     pdf.add_page()
#     #     pdf.set_font("Arial", size=12)

#     #     # Add title
#     #     pdf.set_font("Arial", style="B", size=16)
#     #     pdf.cell(200, 10, txt="Habitat Change Report", ln=True, align="C")
#     #     pdf.ln(10)

#     #     # Add map
#     #     pdf.set_font("Arial", size=12)
#     #     pdf.cell(200, 10, txt="Map Overview", ln=True, align="L")
#     #     pdf.ln(5)
 
#     #     map=st.session_state.map
#     #     img_data=map._to_png(5)
#     #     img = Image.open(io.BytesIO(img_data))
#     #     img.save('map_image.png')
#     #     pdf.image("map_image.png", x=10, y=None, w=190)
#     #     pdf.ln(10)

#     # # Add data table
#     #     pdf.cell(200, 10, txt="Population Properties Table", ln=True, align="L")
#     #     pdf.ln(5)

#     #     # Create a Plotly table
#     #     table_data = st.session_state.properties
#     #     fig_table = go.Figure(data=[go.Table(
#     #         header=dict(values=list(table_data.columns),
#     #                     fill_color='paleturquoise',
#     #                     align='left'),
#     #         cells=dict(values=[table_data[col] for col in table_data.columns],
#     #                 fill_color='lavender',
#     #                 align='left'))
#     #     ])

#     #     # Save the table as an image
#     #     fig_table.write_image("table_plot.png")

#     #     # Add the table image to the PDF
#     #     pdf.image("table_plot.png", x=10, y=None, w=190)
#     #     pdf.ln(10)

#     #     # Add NE plot
#     #     pdf.ln(5)
#     #     ne_fig.write_image("ne_plot.png")
#     #     pdf.image("ne_plot.png", x=10, y=None, w=190)
#     #     pdf.ln(10)

#     #     # Add relative habitat change plot
#     #     pdf.ln(5)
#     #     rel_change_fig.write_image("rel_change_plot.png")
#     #     pdf.image("rel_change_plot.png", x=10, y=None, w=190)
#     #     pdf.ln(10)

#     #     # Add area trends plot
#     #     pdf.ln(5)
#     #     area_fig.write_image("area_plot.png")
#     #     pdf.image("area_plot.png", x=10, y=None, w=190)
#     #     pdf.ln(10)

#     #     # Add indicators
#     #     pdf.cell(200, 10, txt="Indicators", ln=True, align="L")
#     #     pdf.ln(5)
#     #     pdf.cell(0, 10, txt=f"NE>500: {ratio_ne_greater_500:.2f}", ln=True)
#     #     pdf.cell(0, 10, txt=f"PM: {ratio_ne_greater_50:.2f}", ln=True)

#     #     # Save and download PDF
#     #     pdf_output = io.BytesIO()
#     #     pdf_output.write(pdf.output(dest='S').encode('latin1'))
#     #     st.download_button(
#     #         label="Download PDF Report",
#     #         data=pdf_output.getvalue(),
#     #         file_name="Habitat_Change_Report.pdf",
#     #         mime="application/pdf",
#     #     )