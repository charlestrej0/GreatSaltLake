# Great Salt Lake Monthly Water-Balance Dataset

Monthly dataset for water-balance modeling of Great Salt Lake, Utah, from 1847-10 to 2026-11. It combines USGS lake elevation (converted to surface area and volume with USGS bathymetry), gauged river inflow, NOAA station precipitation and weather, and ERA5-Land and gridMET climate variables that drive lake evaporation (radiation, temperature, humidity, wind, reference evapotranspiration). Values are in US customary units. The dataset is regenerated from public sources by open scripts and updated regularly.

## Files

| File | Contents |
|---|---|
| `gsl_monthly_master.csv` | One row per month (month-end dates), 95 columns |
| `gsl_monthly_master_data_dictionary.csv` | Meaning, units, source, and monthly aggregation of every column |
| `data_status.json` | When each source was last updated and the latest date it covers |

## Coverage at this upload (2026-11-23)

| Source | From | Through |
|---|---|---|
| Lake elevation (USGS 10010000) | 1847-10 | 2026-11-16 |
| Streamflow (11 USGS gauges) | 1907-10 | 2026-11-22 |
| NOAA station precipitation | 1893-01 | 2026-11-14 |
| NOAA station weather | 1948-01 | 2026-11-16 |
| ERA5-Land | 1950-01 | 2025-12-31 |
| gridMET | 1979-01 | 2026-11-10 |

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
  Change Service information (2026). Neither the European Commission nor
  ECMWF is responsible for any use of this information.
- Abatzoglou, J.T., 2013, Development of gridded surface meteorological data for ecological
  applications and modelling: International Journal of Climatology, https://doi.org/10.1002/joc.3413

## Reproducibility

All data are downloaded and processed by open scripts; see
https://github.com/charlestrej0/GreatSaltLake (`GreatSaltLake/scripts_py/update_all_data.py`).
