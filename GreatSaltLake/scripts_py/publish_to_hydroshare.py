"""
publish_to_hydroshare.py

Share the Great Salt Lake monthly master dataset on HydroShare.

Usage (from the GreatSaltLake folder):

    .venv/Scripts/python.exe scripts_py/publish_to_hydroshare.py --build-only
        Write the data dictionary and the HydroShare description into
        processed_data/ so you can review them. No network access.

    .venv/Scripts/python.exe scripts_py/publish_to_hydroshare.py
        Build, then ask for your HydroShare username and password (typed
        into this terminal; nothing is saved) and upload to a PRIVATE
        resource. The first run creates the resource and stores its ID in
        processed_data/hydroshare_resource.json; later runs update that same
        resource with the latest files and description.

Making the resource public, or publishing it with a DOI (which freezes it
permanently), is done by hand on the HydroShare website after review.

Files uploaded
    gsl_monthly_master.csv                  the dataset
    gsl_monthly_master_data_dictionary.csv  every column: meaning, units,
                                            source, monthly aggregation
    data_status.json                        when each source was updated and
                                            the latest date it covers
    README.md                               the description shown on HydroShare
"""

import argparse
import json
import shutil
import sys
import tempfile
from datetime import date
from pathlib import Path

import pandas as pd


# ------------------------------------------------------------
# 1. Files
# ------------------------------------------------------------

PROJECT_FOLDER = Path(__file__).resolve().parent.parent
RAW_DATA_FOLDER = PROJECT_FOLDER / "raw_data"
PROCESSED_DATA_FOLDER = PROJECT_FOLDER / "processed_data"

MASTER_FILE = PROCESSED_DATA_FOLDER / "gsl_monthly_master.csv"
STATUS_FILE = PROCESSED_DATA_FOLDER / "data_status.json"
STATION_FILE = RAW_DATA_FOLDER / "noaa_gsl_stations.csv"
DICTIONARY_FILE = PROCESSED_DATA_FOLDER / "gsl_monthly_master_data_dictionary.csv"
DESCRIPTION_FILE = PROCESSED_DATA_FOLDER / "hydroshare_readme.md"
RESOURCE_ID_FILE = PROCESSED_DATA_FOLDER / "hydroshare_resource.json"


# ------------------------------------------------------------
# 2. Data dictionary
# ------------------------------------------------------------

LAKE = "USGS NWIS gauge 10010000, Great Salt Lake at Saltair Boat Harbor (south arm)"
HYPSOMETRY = "Lake elevation converted with USGS elevation-area-volume table (Root, 2023), total lake, NGVD29"
STREAMFLOW = "USGS NWIS daily discharge"
NOAA_DAILY = "NOAA GHCN-Daily"
NOAA_HOURLY = "NOAA GHCNh hourly, averaged to daily (UTC) at up to 9 stations"
ERA5 = "ERA5-Land monthly means (Copernicus C3S), averaged over lake-level grid cells"
GRIDMET = "gridMET daily (Abatzoglou, 2013), averaged over lake-level 4 km cells"

MEAN = "monthly mean"
SUM = "monthly sum (blank if under 90% of days have data)"
COUNT = "count"
MONTH_END = "last value in month"
STATIC = "derived"

# column -> (description, units, source, monthly aggregation)
COLUMNS = {
    "Date": ("Month (month-end date, YYYY-MM-DD)", "date", "", ""),

    "Lake_Elevation_Mean_ft": ("Mean lake surface elevation", "ft above NGVD29", LAKE, MEAN),
    "Lake_Elevation_Month_End_ft": ("Last lake surface elevation reading in the month", "ft above NGVD29", LAKE, MONTH_END),
    "Lake_Elevation_Obs_Count": ("Number of lake elevation readings in the month", "count", LAKE, COUNT),
    "Delta_Lake_Elevation_ft": ("Change in month-end elevation from the previous month", "ft", LAKE, STATIC),
    "Lake_Area_Mean_acres": ("Lake surface area at the mean elevation", "acres", HYPSOMETRY, STATIC),
    "Lake_Volume_Mean_acre_ft": ("Lake volume at the mean elevation", "acre-ft", HYPSOMETRY, STATIC),
    "Lake_Volume_Month_End_acre_ft": ("Lake volume at the month-end elevation", "acre-ft", HYPSOMETRY, STATIC),
    "Delta_Lake_Volume_acre_ft": ("Change in month-end volume from the previous month (dV/dt term)", "acre-ft per month", HYPSOMETRY, STATIC),

    "Total_Inflow_Mean_ft3_s": ("Sum of whichever of the 11 inflow gauges report; the set of gauges changes over time (Jordan at Cudahy Lane missing 1969-2023, three gauges start 2024-25), so use Core_Inflow for modeling", "ft3/s", STREAMFLOW, MEAN),
    "Total_Inflow_MAF": ("Monthly volume of Total_Inflow_Mean_ft3_s (same changing gauge set)", "million acre-ft", STREAMFLOW, STATIC),
    "Streamflow_Days_Reporting": ("Days in the month with a total inflow value", "days", STREAMFLOW, COUNT),
    "Core_Inflow_Mean_ft3_s": ("Consistent inflow from the three major rivers: Bear (10126000) + Weber (10141000) + Jordan River and Surplus Canal combined (10170490), on days all three report; blank if under 90% of days complete", "ft3/s", STREAMFLOW, MEAN),
    "Core_Inflow_acre_ft": ("Monthly volume of Core_Inflow_Mean_ft3_s (the Q_in term)", "acre-ft per month", STREAMFLOW, STATIC),
    "Core_Inflow_Days_Complete": ("Days in the month when all three core gauges report", "days", STREAMFLOW, COUNT),

    "NOAA_Station_Mean_Precip_in": ("Average of station monthly precipitation totals (includes mountain stations; not direct-on-lake precipitation)", "in", NOAA_DAILY, "mean across stations of monthly sums"),
    "NOAA_Stations_Reporting": ("Number of precipitation stations with data in the month", "count", NOAA_DAILY, COUNT),
    "NOAA_Station_Mean_Temperature_F": ("Air temperature, average across stations", "deg F", NOAA_HOURLY, MEAN),
    "NOAA_Weather_Stations_Reporting": ("Average number of weather stations reporting temperature per day", "count", NOAA_HOURLY, MEAN),
    "NOAA_Station_Mean_Humidity_percent": ("Relative humidity, average across stations", "%", NOAA_HOURLY, MEAN),
    "NOAA_Station_Mean_Pressure_inHg": ("Station-level air pressure, average across stations (varies with station elevation)", "inHg", NOAA_HOURLY, MEAN),
    "NOAA_Station_Mean_Wind_mph": ("Wind speed, average across stations", "mph", NOAA_HOURLY, MEAN),
    "NOAA_Station_Mean_DewPoint_F": ("Dew point temperature, average across stations", "deg F", NOAA_HOURLY, MEAN),

    "ERA5_Temperature_F": ("2 m air temperature", "deg F", ERA5, MEAN),
    "ERA5_Dew_Point_F": ("2 m dew point temperature", "deg F", ERA5, MEAN),
    "ERA5_Skin_Temperature_F": ("Surface (skin) temperature", "deg F", ERA5, MEAN),
    "ERA5_Surface_Pressure_inHg": ("Surface air pressure", "inHg", ERA5, MEAN),
    "ERA5_Saturation_Vapor_Pressure_inHg": ("Saturation vapor pressure at mean air temperature (FAO-56)", "inHg", ERA5, STATIC),
    "ERA5_Actual_Vapor_Pressure_inHg": ("Actual vapor pressure from mean dew point (FAO-56)", "inHg", ERA5, STATIC),
    "ERA5_Vapor_Pressure_Deficit_inHg": ("Vapor pressure deficit (saturation minus actual)", "inHg", ERA5, STATIC),
    "ERA5_Relative_Humidity_percent": ("Relative humidity from mean temperature and dew point", "%", ERA5, STATIC),
    "ERA5_Wind_U_mph": ("10 m eastward wind component", "mph", ERA5, MEAN),
    "ERA5_Wind_V_mph": ("10 m northward wind component", "mph", ERA5, MEAN),
    "ERA5_Wind_Vector_Speed_mph": ("Speed of the mean wind vector; biased low compared with average wind speed", "mph", ERA5, STATIC),
    "ERA5_Shortwave_Down_BTU_ft2_hr": ("Incoming solar (shortwave) radiation", "BTU/ft2/hr", ERA5, MEAN),
    "ERA5_Longwave_Down_BTU_ft2_hr": ("Incoming thermal (longwave) radiation", "BTU/ft2/hr", ERA5, MEAN),
    "ERA5_Net_Shortwave_BTU_ft2_hr": ("Net solar radiation (incoming minus reflected), land-surface albedo", "BTU/ft2/hr", ERA5, MEAN),
    "ERA5_Net_Longwave_BTU_ft2_hr": ("Net thermal radiation (negative = surface losing heat)", "BTU/ft2/hr", ERA5, MEAN),
    "ERA5_Net_Radiation_BTU_ft2_hr": ("Net radiation (net shortwave + net longwave)", "BTU/ft2/hr", ERA5, MEAN),
    "ERA5_Precipitation_in": ("Total precipitation", "in", ERA5, "monthly total"),
    "ERA5_Evaporation_in": ("Total evaporation from the ERA5-Land land/freshwater-lake model (positive = evaporation)", "in", ERA5, "monthly total"),
    "ERA5_Potential_Evaporation_in": ("Potential evaporation (known to run high in ERA5-Land)", "in", ERA5, "monthly total"),

    "GRIDMET_Tmax_F": ("Daily maximum air temperature", "deg F", GRIDMET, MEAN),
    "GRIDMET_Tmin_F": ("Daily minimum air temperature", "deg F", GRIDMET, MEAN),
    "GRIDMET_Tmean_F": ("Mean of daily max and min temperature", "deg F", GRIDMET, MEAN),
    "GRIDMET_RHmax_percent": ("Daily maximum relative humidity", "%", GRIDMET, MEAN),
    "GRIDMET_RHmin_percent": ("Daily minimum relative humidity", "%", GRIDMET, MEAN),
    "GRIDMET_Specific_Humidity_kg_kg": ("Specific humidity (mass ratio, same value in lb/lb)", "kg/kg", GRIDMET, MEAN),
    "GRIDMET_VPD_inHg": ("Vapor pressure deficit", "inHg", GRIDMET, MEAN),
    "GRIDMET_Shortwave_Down_BTU_ft2_hr": ("Incoming solar (shortwave) radiation", "BTU/ft2/hr", GRIDMET, MEAN),
    "GRIDMET_Wind_Speed_mph": ("10 m wind speed", "mph", GRIDMET, MEAN),
    "GRIDMET_Precipitation_in": ("Precipitation", "in", GRIDMET, SUM),
    "GRIDMET_Reference_ET_Grass_in": ("ASCE reference evapotranspiration, grass", "in", GRIDMET, SUM),
    "GRIDMET_Reference_ET_Alfalfa_in": ("ASCE reference evapotranspiration, alfalfa", "in", GRIDMET, SUM),
    "GRIDMET_Days_Reporting": ("Days in the month with gridMET data", "days", GRIDMET, COUNT),
}

# Streamflow gauge columns: name in master -> USGS site number
GAUGES = {
    "Bear (ft^3/s)": ("10126000", "Bear River near Corinne"),
    "Weber (ft^3/s)": ("10141000", "Weber River near Plain City"),
    "N-Fork Weber (ft^3/s)": ("10141200", "North Fork Weber River near Hooper"),
    "S-Fork Weber (ft^3/s)": ("10141100", "South Fork Weber River near Hooper"),
    "Howard Slough (ft^3/s)": ("10141410", "Howard Slough at Howard Slough WMA near Hooper"),
    "Kays Creek (ft^3/s)": ("10141450", "Kays Creek near Layton"),
    "Farmington CR Abv Div (ft^3/s)": ("10142000", "Farmington Creek above diversion near Farmington"),
    "Salt Lake City Sewage Canal (ft^3/s)": ("10172625", "Salt Lake City Sewage Canal near Farmington"),
    "Jordan (ft^3/s)": ("10172600", "Jordan River at Cudahy Lane near Salt Lake City"),
    "Goggin Drain (ft^3/s)": ("10172630", "Goggin Drain near Magna"),
    "Lee Creek (ft^3/s)": ("10172640", "Lee Creek near Magna"),
    "Jordan + Surplus Canal (ft^3/s)": ("10170490", "Jordan River and Surplus Canal combined at Salt Lake City (part of Core_Inflow; not in Total_Inflow, to avoid counting Jordan water twice)"),
}


def build_dictionary(master_columns):
    stations = pd.read_csv(STATION_FILE).set_index("ID") if STATION_FILE.exists() else None
    rows = []
    undescribed = []

    for column in master_columns:
        if column in COLUMNS:
            description, units, source, aggregation = COLUMNS[column]
        elif column in GAUGES:
            site, name = GAUGES[column]
            description = f"Discharge, {name}"
            units, source, aggregation = "ft3/s", f"{STREAMFLOW}, site {site}", MEAN
        elif column.startswith("NOAA_") and column.endswith("_Monthly_Precip_in"):
            station_id = column[len("NOAA_"):-len("_Monthly_Precip_in")]
            name = ""
            if stations is not None and station_id in stations.index:
                row = stations.loc[station_id]
                name = f" at {row['Name'].title()} ({row['Latitude']:.3f}, {row['Longitude']:.3f}, {row['Elevation_m'] * 3.28084:,.0f} ft)"
            description = f"Precipitation, station {station_id}{name}"
            units, source, aggregation = "in", NOAA_DAILY, "monthly sum"
        else:
            undescribed.append(column)
            continue

        rows.append({
            "Column": column,
            "Description": description,
            "Units": units,
            "Source": source,
            "Monthly_Aggregation": aggregation,
        })

    if undescribed:
        sys.exit(
            "These master columns have no description; add them to COLUMNS in "
            f"publish_to_hydroshare.py before publishing: {undescribed}"
        )
    return pd.DataFrame(rows)


# ------------------------------------------------------------
# 3. HydroShare description
# ------------------------------------------------------------

TITLE = "Great Salt Lake Monthly Water-Balance Dataset"

KEYWORDS = [
    "Great Salt Lake", "Utah", "water balance", "lake volume", "lake level",
    "evaporation", "streamflow", "precipitation", "climate", "ERA5-Land",
    "gridMET", "hypsometry", "terminal lake",
]


def coverage_text(status):
    names = {
        "lake_elevation": "Lake elevation (USGS 10010000)",
        "streamflow": "Streamflow (12 USGS gauges)",
        "noaa_precipitation": "NOAA station precipitation",
        "noaa_weather": "NOAA station weather",
        "era5": "ERA5-Land",
        "gridmet": "gridMET",
    }
    lines = []
    for key, label in names.items():
        info = status.get("steps", {}).get(key, {})
        if info.get("first_date"):
            lines.append(f"| {label} | {info['first_date'][:7]} | {info['last_date']} |")
    return "\n".join(lines)


def build_description(master, status):
    first = master["Date"].min()[:7]
    last = master["Date"].max()[:7]
    abstract = (
        "Monthly dataset for water-balance modeling of Great Salt Lake, Utah, "
        f"from {first} to {last}. It combines USGS lake elevation (converted to "
        "surface area and volume with USGS bathymetry), gauged river inflow, NOAA "
        "station precipitation and weather, and ERA5-Land and gridMET climate "
        "variables that drive lake evaporation (radiation, temperature, humidity, "
        "wind, reference evapotranspiration). Values are in US customary units. "
        "The dataset is regenerated from public sources by open scripts and "
        "updated regularly."
    )

    text = f"""# {TITLE}

{abstract}

## Files

| File | Contents |
|---|---|
| `gsl_monthly_master.csv` | One row per month (month-end dates), {len(master.columns)} columns |
| `gsl_monthly_master_data_dictionary.csv` | Meaning, units, source, and monthly aggregation of every column |
| `data_status.json` | When each source was last updated and the latest date it covers |

## Coverage at this upload ({date.today():%Y-%m-%d})

| Source | From | Through |
|---|---|---|
{coverage_text(status)}

## Water balance

The dataset supports the lake water balance

    dV/dt = Q_in + A(h) * (P - E) + Q_other

with `Delta_Lake_Volume_acre_ft` (dV/dt), gauged inflow (`Core_Inflow_acre_ft`),
lake area (`Lake_Area_Mean_acres`), direct precipitation (`GRIDMET_Precipitation_in`
or `ERA5_Precipitation_in`), and evaporation drivers. `Q_other` (groundwater,
ungauged inflow, withdrawals) is not measured.

## Important caveats

- Lake elevation is measured in the **south arm** (Saltair). Total-lake area and
  volume from a single gauge are approximate when the north and south arms differ.
- `NOAA_Station_Mean_Precip_in` averages stations that include mountain sites; for
  precipitation falling directly on the lake use gridMET or ERA5-Land.
- `ERA5_Wind_Vector_Speed_mph` is the speed of the mean wind vector and runs low;
  prefer `GRIDMET_Wind_Speed_mph`.
- ERA5-Land evaporation and radiation come from a land / freshwater-lake model;
  they are not measurements of hypersaline-lake evaporation.
- Monthly sums are left blank when fewer than 90% of days have data, so the
  current partial month is blank for gridMET amounts.
- For inflow use `Core_Inflow_acre_ft` (Bear + Weber + Jordan/Surplus Canal, the same
  three rivers every month). `Total_Inflow` sums whichever gauges report, so it jumps
  when gauges start or stop. Not all inflow to the lake is gauged, and the core series
  is blank during the Bear River gauge gap (Oct 1957 - Sep 1963).

## Sources and acknowledgements

- U.S. Geological Survey, National Water Information System (lake elevation and streamflow), public domain.
- Root, J.C., 2023, Half-meter topobathymetric elevation model and elevation-area-volume tables for
  Great Salt Lake, Utah, 2002-2016: USGS data release, https://doi.org/10.5066/P9DGG75W
- NOAA National Centers for Environmental Information, GHCN-Daily and GHCNh (hourly).
- Muñoz-Sabater, J., et al., 2021, ERA5-Land: Earth System Science Data,
  https://doi.org/10.5194/essd-13-4349-2021. Contains modified Copernicus Climate
  Change Service information ({date.today():%Y}). Neither the European Commission nor
  ECMWF is responsible for any use of this information.
- Abatzoglou, J.T., 2013, Development of gridded surface meteorological data for ecological
  applications and modelling: International Journal of Climatology, https://doi.org/10.1002/joc.3413

## Reproducibility

All data are downloaded and processed by open scripts; see
https://github.com/charlestrej0/GreatSaltLake (`GreatSaltLake/scripts_py/update_all_data.py`).
"""
    return abstract, text


# ------------------------------------------------------------
# 4. Build, then optionally upload
# ------------------------------------------------------------

parser = argparse.ArgumentParser(description="Share the GSL master dataset on HydroShare.")
parser.add_argument("--build-only", action="store_true", help="write dictionary and description; do not upload")
args = parser.parse_args()

master = pd.read_csv(MASTER_FILE, dtype={"Date": str})
status = json.loads(STATUS_FILE.read_text(encoding="utf-8")) if STATUS_FILE.exists() else {}

dictionary = build_dictionary(master.columns)
dictionary.to_csv(DICTIONARY_FILE, index=False)
abstract, description = build_description(master, status)
DESCRIPTION_FILE.write_text(description, encoding="utf-8")

print(f"Data dictionary: {DICTIONARY_FILE} ({len(dictionary)} columns described)")
print(f"Description:     {DESCRIPTION_FILE}")

if args.build_only:
    sys.exit(0)

from hsclient import HydroShare  # imported here so --build-only needs no extra package

print("\nSign in to HydroShare (your password is not saved).")
hs = HydroShare()
hs.sign_in()

resource_id = None
if RESOURCE_ID_FILE.exists():
    resource_id = json.loads(RESOURCE_ID_FILE.read_text(encoding="utf-8")).get("resource_id")

if resource_id:
    print(f"Updating existing resource {resource_id}...")
    resource = hs.resource(resource_id)
else:
    print("Creating a new private resource...")
    resource = hs.create()
    resource_id = resource.resource_id
    RESOURCE_ID_FILE.write_text(
        json.dumps({
            "resource_id": resource_id,
            "url": f"https://www.hydroshare.org/resource/{resource_id}/",
            "created": date.today().isoformat(),
        }, indent=2),
        encoding="utf-8",
    )

resource.metadata.title = TITLE
resource.metadata.abstract = abstract
resource.metadata.subjects = KEYWORDS
resource.save()

uploads = {
    "gsl_monthly_master.csv": MASTER_FILE,
    "gsl_monthly_master_data_dictionary.csv": DICTIONARY_FILE,
    "data_status.json": STATUS_FILE,
    "README.md": DESCRIPTION_FILE,
}

def remove_existing(resource, name):
    """
    Delete an earlier copy of `name` so it can be re-uploaded. HydroShare turns
    uploaded CSVs into "CSV aggregations", which resource.files() does not list
    and which must be deleted as an aggregation, not as a plain file.
    """
    for aggregation in resource.aggregations():
        if any(file.path == name for file in aggregation.files()):
            resource.aggregation_delete(aggregation)
            return True
    if resource.file(path=name):
        resource.file_delete(name)
        resource.refresh()
        return True
    return False


# ignore_cleanup_errors: hsclient leaves uploaded files open, which blocks
# deleting the temporary folder on Windows.
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as staging:
    for name, source in uploads.items():
        if not source.exists():
            print(f"  Skipping {name} (not found)")
            continue
        staged = Path(staging) / name
        shutil.copyfile(source, staged)
        replaced = remove_existing(resource, name)
        resource.file_upload(str(staged))
        print(f"  {'Replaced' if replaced else 'Uploaded'} {name}")

print(f"\nDone. Resource (private): https://www.hydroshare.org/resource/{resource_id}/")
print("Review it on HydroShare, then set Sharing Status to Public when ready.")
