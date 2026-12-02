"""
Monthly evaporation model for Great Salt Lake.

Gives the E term of the water balance

    dV/dt = Q_in + A(h) * (P - E) + Q_other

as a function of weather AND lake volume, so it can be used inside the
differential-equation model:

    E(t, V) = k * E_penman(weather(t), a_w(V), depth(V))

Steps
-----
1. Penman open-water evaporation (Penman 1948, wind function of Penman 1956),
   computed monthly from the master table.
     * gridMET version (1979-present): radiation, temperature, humidity, wind.
       Net longwave from the FAO-56 formula.
     * ERA5-Land version (1950-last full year): ERA5 radiation (incl. measured
       longwave down), temperature, vapor pressure, with NOAA station wind
       (ERA5 monthly wind is biased low).
2. Salinity correction. Salt lowers the saturation vapor pressure of the brine
   by its water activity a_w (Salhotra et al. 1985; Calder & Neal 1984):
       e_s,brine = a_w * e_s
   Salinity comes from volume: C = M_salt / V (dissolved salt is ~conserved
   while volume changes), so evaporation slows as the lake shrinks. This is
   the feedback that stabilizes the lake level.
3. Heat storage. The lake stores heat in spring and releases it in fall,
   shifting evaporation later in the year: G = rho * c_w * depth * dT/dt,
   with depth = V / A and water temperature approximated by air temperature.
4. Calibration against the observed water balance (no evaporation
   measurements exist for the whole lake):
       dV = a * Q_core + A * P - k * A * E_penman + b * A
   a scales gauged inflow up to total surface inflow, k corrects the Penman
   estimate, b (in/month) absorbs the remaining unmeasured terms
   (groundwater, ungauged inflow, withdrawals).

Outputs
-------
processed_data/gsl_evaporation_model.csv        monthly E series (inches, acre-ft)
processed_data/gsl_evaporation_parameters.json  fitted a, k, b and constants
processed_data/gsl_evaporation_check.png        annual model vs. water balance

Run from the GreatSaltLake folder:
    .venv/Scripts/python.exe scripts_py/model_evaporation.py
"""

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
MASTER = ROOT / "processed_data" / "gsl_monthly_master.csv"
OUT_CSV = ROOT / "processed_data" / "gsl_evaporation_model.csv"
OUT_JSON = ROOT / "processed_data" / "gsl_evaporation_parameters.json"
OUT_PNG = ROOT / "processed_data" / "gsl_evaporation_check.png"

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
LAT_DEG = 41.1                 # lake center
ELEV_M = 1280.0                # lake surface, ~4200 ft
ALBEDO_WATER = 0.08
EMISSIVITY_WATER = 0.97
SIGMA = 4.903e-9               # Stefan-Boltzmann, MJ m-2 K-4 day-1
LAMBDA = 2.45                  # latent heat, MJ/kg
RHO_W = 1000.0                 # kg/m3
CW = 4.186e-3                  # MJ kg-1 K-1

# Dissolved salt that stays in solution (metric tonnes). Placeholder chosen so
# south-arm salinity is ~160 g/L at 8 million acre-ft and ~45 g/L at the 1987
# high stand; replace with a fit to UGS brine data when it is collected.
SALT_MASS_TONNES = 1.6e9
SATURATION_G_L = 330.0         # NaCl-dominated brine saturates near 26 % by weight

ACRE_FT_M3 = 1233.48
ACRE_M2 = 4046.86
FT_M = 0.3048
BTU_FT2_HR_TO_W_M2 = 3.15459
W_M2_TO_MJ_DAY = 0.0864
INHG_TO_KPA = 3.38639
MPH_TO_M_S = 0.44704
WIND_10M_TO_2M = 4.87 / np.log(67.8 * 10 - 5.42)   # FAO-56 log profile


# ---------------------------------------------------------------------------
# Physics helpers (all SI: degC, kPa, MJ m-2 day-1, m/s, mm/day)
# ---------------------------------------------------------------------------
def f_to_c(f):
    return (f - 32.0) * 5.0 / 9.0


def sat_vp(t_c):
    """Saturation vapor pressure over fresh water (kPa), FAO-56 eq. 11."""
    return 0.6108 * np.exp(17.27 * t_c / (t_c + 237.3))


def sat_vp_slope(t_c):
    """Slope of the saturation curve (kPa/degC), FAO-56 eq. 13."""
    return 4098.0 * sat_vp(t_c) / (t_c + 237.3) ** 2


def psychrometric(p_kpa):
    return 0.000665 * p_kpa


def salinity_g_l(volume_acre_ft, salt_mass_tonnes=SALT_MASS_TONNES):
    """Dissolved salt concentration (g/L) from lake volume, capped at saturation."""
    v_m3 = np.asarray(volume_acre_ft, dtype=float) * ACRE_FT_M3
    c = salt_mass_tonnes * 1000.0 / v_m3          # kg/m3 = g/L
    return np.minimum(c, SATURATION_G_L)


def water_activity(c_g_l):
    """
    Water activity of a NaCl-dominated brine.

    Concentration -> mass fraction (brine density ~ 1000 + 0.69 C) -> molality,
    then a_w ~ 1 - 0.0336 * m, which matches NaCl tables (0.98 for seawater,
    ~0.75 at saturation) and published GSL values (~0.9 south arm,
    ~0.75 north arm).
    """
    c = np.asarray(c_g_l, dtype=float)
    rho = 1000.0 + 0.69 * c
    s = c / rho
    molality = s / (1.0 - s) / 0.05844
    return np.clip(1.0 - 0.0336 * molality, 0.70, 1.0)


def extraterrestrial_radiation(dates):
    """Mean daily Ra (MJ m-2 day-1) on the 15th of each month, FAO-56 eq. 21."""
    doy = pd.DatetimeIndex(dates).to_period("M").to_timestamp().day_of_year.values + 14
    phi = np.radians(LAT_DEG)
    dr = 1 + 0.033 * np.cos(2 * np.pi * doy / 365)
    decl = 0.409 * np.sin(2 * np.pi * doy / 365 - 1.39)
    ws = np.arccos(-np.tan(phi) * np.tan(decl))
    return (24 * 60 / np.pi) * 0.0820 * dr * (
        ws * np.sin(phi) * np.sin(decl) + np.cos(phi) * np.cos(decl) * np.sin(ws)
    )


def penman(rn, g, t_c, e_a, u2, p_kpa, a_w=1.0):
    """
    Penman open-water evaporation (mm/day) with a salinity-reduced surface
    vapor pressure. With a_w = 1 this is the standard freshwater Penman.

        E = [a_w*D*(Rn - G) + gamma*f(u)*(a_w*e_s - e_a)] / [lambda*(a_w*D + gamma)]
        f(u) = 6.43 * (1 + 0.536 * u2)          (MJ m-2 day-1 kPa-1)
    """
    delta = a_w * sat_vp_slope(t_c)
    gamma = psychrometric(p_kpa)
    fu = 6.43 * (1.0 + 0.536 * u2)
    deficit = a_w * sat_vp(t_c) - e_a
    return (delta * (rn - g) + gamma * fu * deficit) / (LAMBDA * (delta + gamma))


def heat_storage(t_c, depth_m):
    """
    Monthly heat-storage flux G (MJ m-2 day-1) = rho*c*depth*dT/dt, using a
    centered monthly difference of air temperature as a proxy for water
    temperature. Positive in spring (lake warming), negative in fall.
    """
    t = pd.Series(t_c)
    dt_dt = (t.shift(-1) - t.shift(1)) / 2.0 / 30.4          # degC per day
    return (RHO_W * CW * depth_m * dt_dt).to_numpy()


# ---------------------------------------------------------------------------
# Build Penman estimates from the master table
# ---------------------------------------------------------------------------
def lake_state(df):
    area_m2 = df["Lake_Area_Mean_acres"] * ACRE_M2
    vol_m3 = df["Lake_Volume_Mean_acre_ft"] * ACRE_FT_M3
    depth = (vol_m3 / area_m2).to_numpy()
    c = salinity_g_l(df["Lake_Volume_Mean_acre_ft"])
    return depth, c, water_activity(c)


def penman_gridmet(df, depth, a_w):
    tmax = f_to_c(df["GRIDMET_Tmax_F"])
    tmin = f_to_c(df["GRIDMET_Tmin_F"])
    t = (tmax + tmin) / 2.0
    p = 101.3 * ((293.0 - 0.0065 * ELEV_M) / 293.0) ** 5.26
    q = df["GRIDMET_Specific_Humidity_kg_kg"]
    e_a = q * p / (0.622 + 0.378 * q)
    rs = df["GRIDMET_Shortwave_Down_BTU_ft2_hr"] * BTU_FT2_HR_TO_W_M2 * W_M2_TO_MJ_DAY
    rso = (0.75 + 2e-5 * ELEV_M) * extraterrestrial_radiation(df["Date"])
    cloud = np.clip(1.35 * rs / rso - 0.35, 0.05, 1.0)
    tk4 = ((tmax + 273.16) ** 4 + (tmin + 273.16) ** 4) / 2.0
    rnl = SIGMA * tk4 * (0.34 - 0.14 * np.sqrt(e_a)) * cloud
    rn = (1 - ALBEDO_WATER) * rs - rnl
    u2 = df["GRIDMET_Wind_Speed_mph"] * MPH_TO_M_S * WIND_10M_TO_2M
    g = heat_storage(t.to_numpy(), depth)
    fresh = penman(rn, g, t, e_a, u2, p, 1.0)
    salt = penman(rn, g, t, e_a, u2, p, a_w)
    return fresh, salt


def penman_era5(df, depth, a_w):
    t = f_to_c(df["ERA5_Temperature_F"])
    p = df["ERA5_Surface_Pressure_inHg"] * INHG_TO_KPA
    e_a = df["ERA5_Actual_Vapor_Pressure_inHg"] * INHG_TO_KPA
    to_mj = BTU_FT2_HR_TO_W_M2 * W_M2_TO_MJ_DAY
    sw = df["ERA5_Shortwave_Down_BTU_ft2_hr"] * to_mj
    lw = df["ERA5_Longwave_Down_BTU_ft2_hr"] * to_mj
    # Outgoing longwave from a water surface at (approximately) air temperature.
    rn = (1 - ALBEDO_WATER) * sw + EMISSIVITY_WATER * (lw - SIGMA * (t + 273.16) ** 4)
    u2 = df["NOAA_Station_Mean_Wind_mph"] * MPH_TO_M_S * WIND_10M_TO_2M
    g = heat_storage(t.to_numpy(), depth)
    fresh = penman(rn, g, t, e_a, u2, p, 1.0)
    salt = penman(rn, g, t, e_a, u2, p, a_w)
    return fresh, salt


def mm_day_to_in_month(e_mm_day, dates):
    days = pd.to_datetime(dates).dt.days_in_month
    return np.clip(e_mm_day, 0, None) * days / 25.4


# ---------------------------------------------------------------------------
# Calibration against the water balance
# ---------------------------------------------------------------------------
def calibrate(df, e_col, p_col):
    """
    Least squares on monthly volume change (acre-ft):
        dV = a*Q_core + A*P/12 - k*A*E/12 + b*A/12
    Returns a, k, b (b in inches/month) and fit statistics.
    """
    cols = ["Delta_Lake_Volume_acre_ft", "Core_Inflow_acre_ft",
            "Lake_Area_Mean_acres", e_col, p_col]
    d = df.dropna(subset=cols).copy()
    area = d["Lake_Area_Mean_acres"].to_numpy()
    y = d["Delta_Lake_Volume_acre_ft"].to_numpy() - area * d[p_col].to_numpy() / 12.0
    x = np.column_stack([
        d["Core_Inflow_acre_ft"].to_numpy(),
        -area * d[e_col].to_numpy() / 12.0,
        area / 12.0,
    ])
    (a, k, b), *_ = np.linalg.lstsq(x, y, rcond=None)
    pred_dv = x @ np.array([a, k, b]) + area * d[p_col].to_numpy() / 12.0
    obs_dv = d["Delta_Lake_Volume_acre_ft"].to_numpy()
    r2_month = 1 - np.sum((obs_dv - pred_dv) ** 2) / np.sum((obs_dv - obs_dv.mean()) ** 2)

    # Water years (Oct-Sep), complete ones only.
    wy = d["Date"].dt.year + (d["Date"].dt.month >= 10)
    annual = pd.DataFrame({"wy": wy, "obs": obs_dv, "pred": pred_dv})
    counts = annual.groupby("wy").size()
    annual = annual.groupby("wy")[["obs", "pred"]].sum()[counts == 12]
    r2_year = 1 - ((annual.obs - annual.pred) ** 2).sum() / ((annual.obs - annual.obs.mean()) ** 2).sum()

    return {
        "a_inflow_scale": float(a),
        "k_evaporation_scale": float(k),
        "b_other_in_per_month": float(b),
        "months_used": int(len(d)),
        "period": f"{d['Date'].min():%Y-%m} to {d['Date'].max():%Y-%m}",
        "r2_monthly_dV": float(r2_month),
        "r2_water_year_dV": float(r2_year),
        "water_years_used": int(len(annual)),
    }, annual


def main():
    df = pd.read_csv(MASTER, parse_dates=["Date"])
    depth, conc, a_w = lake_state(df)

    out = pd.DataFrame({"Date": df["Date"]})
    out["Lake_Area_Mean_acres"] = df["Lake_Area_Mean_acres"]
    out["Lake_Volume_Mean_acre_ft"] = df["Lake_Volume_Mean_acre_ft"]
    out["Mean_Depth_ft"] = depth / FT_M
    out["Salinity_Modeled_g_L"] = conc
    out["Water_Activity"] = a_w

    for name, fn in [("GRIDMET", penman_gridmet), ("ERA5", penman_era5)]:
        fresh, salt = fn(df, depth, a_w)
        out[f"{name}_Penman_Fresh_in"] = mm_day_to_in_month(fresh, df["Date"])
        out[f"{name}_Penman_Saline_in"] = mm_day_to_in_month(salt, df["Date"])

    # Calibration inputs carried along for the fit
    for c in ["Delta_Lake_Volume_acre_ft", "Core_Inflow_acre_ft",
              "GRIDMET_Precipitation_in", "ERA5_Precipitation_in"]:
        out[c] = df[c]

    fits = {}
    annual_tables = {}
    for name in ["GRIDMET", "ERA5"]:
        for kind in ["Fresh", "Saline"]:
            key = f"{name}_{kind}"
            fits[key], annual_tables[key] = calibrate(
                out, f"{name}_Penman_{kind}_in", f"{name}_Precipitation_in")

    # Calibrated evaporation (depth and volume) for the two saline versions
    for name in ["GRIDMET", "ERA5"]:
        k = fits[f"{name}_Saline"]["k_evaporation_scale"]
        out[f"{name}_Evaporation_Model_in"] = k * out[f"{name}_Penman_Saline_in"]
        out[f"{name}_Evaporation_Model_acre_ft"] = (
            out[f"{name}_Evaporation_Model_in"] * out["Lake_Area_Mean_acres"] / 12.0)

    # Water-balance "observed" evaporation, using the gridMET fit's a and b
    f = fits["GRIDMET_Saline"]
    out["Evaporation_Water_Balance_in"] = (
        (f["a_inflow_scale"] * out["Core_Inflow_acre_ft"] - out["Delta_Lake_Volume_acre_ft"])
        * 12.0 / out["Lake_Area_Mean_acres"]
        + out["GRIDMET_Precipitation_in"] + f["b_other_in_per_month"])

    keep = [c for c in out.columns if c not in
            ("Delta_Lake_Volume_acre_ft", "Core_Inflow_acre_ft",
             "GRIDMET_Precipitation_in", "ERA5_Precipitation_in")]
    out[keep].round({c: 4 for c in keep if c != "Date"}).to_csv(OUT_CSV, index=False)

    params = {
        "model": "E = k * Penman(weather, a_w(V), G(V/A)); dV = a*Q_core + A*(P - E) + b*A",
        "constants": {
            "salt_mass_tonnes": SALT_MASS_TONNES,
            "saturation_g_L": SATURATION_G_L,
            "albedo_water": ALBEDO_WATER,
            "elevation_m": ELEV_M,
            "latitude_deg": LAT_DEG,
        },
        "fits": fits,
    }
    OUT_JSON.write_text(json.dumps(params, indent=2))

    # ---- report ------------------------------------------------------------
    print("Calibration  dV = a*Q_core + A*(P - k*E_penman) + b*A")
    print(f"{'version':16s} {'period':18s} {'a':>6s} {'k':>6s} {'b in/mo':>8s} {'R2 month':>9s} {'R2 WY':>6s}")
    for key, f in fits.items():
        print(f"{key:16s} {f['period']:18s} {f['a_inflow_scale']:6.2f} "
              f"{f['k_evaporation_scale']:6.2f} {f['b_other_in_per_month']:8.2f} "
              f"{f['r2_monthly_dV']:9.2f} {f['r2_water_year_dV']:6.2f}")

    wy = out["Date"].dt.year + (out["Date"].dt.month >= 10)
    full = out.groupby(wy).size() == 12
    ann = out.groupby(wy)[["GRIDMET_Evaporation_Model_in", "Evaporation_Water_Balance_in",
                           "Water_Activity"]].agg(
        {"GRIDMET_Evaporation_Model_in": "sum", "Evaporation_Water_Balance_in": "sum",
         "Water_Activity": "mean"})[full]
    ann = ann[ann.index >= 1980]
    print("\nWater-year evaporation (in/yr), model vs. water balance:")
    print(ann.round(2).tail(12).to_string())
    clim = out[out["Date"].dt.year >= 1980].groupby(out["Date"].dt.month)[
        ["GRIDMET_Evaporation_Model_in", "Evaporation_Water_Balance_in"]].mean()
    print("\nMean monthly evaporation (in), 1980-present:")
    print(clim.round(2).T.to_string())

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig, axes = plt.subplots(1, 2, figsize=(12, 4.2))
        axes[0].plot(ann.index, ann["Evaporation_Water_Balance_in"], "o-", label="Water balance")
        axes[0].plot(ann.index, ann["GRIDMET_Evaporation_Model_in"], "s-", label="Penman, saline, calibrated")
        axes[0].set_title("Water-year lake evaporation")
        axes[0].set_ylabel("inches / year")
        axes[0].legend()
        axes[1].plot(clim.index, clim["Evaporation_Water_Balance_in"], "o-", label="Water balance")
        axes[1].plot(clim.index, clim["GRIDMET_Evaporation_Model_in"], "s-", label="Model")
        axes[1].set_xticks(range(1, 13))
        axes[1].set_title("Mean monthly evaporation, 1980-present")
        axes[1].set_xlabel("month")
        axes[1].set_ylabel("inches / month")
        axes[1].legend()
        fig.tight_layout()
        fig.savefig(OUT_PNG, dpi=130)
        print(f"\nWrote {OUT_PNG.relative_to(ROOT)}")
    except ImportError:
        pass
    print(f"Wrote {OUT_CSV.relative_to(ROOT)} and {OUT_JSON.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
