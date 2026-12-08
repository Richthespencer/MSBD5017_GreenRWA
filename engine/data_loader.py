"""
Module 1 Data Loader: NASA POWER API fetcher and multi-hazard scenario generator
Fetches hourly climate variables:
- T2M: Temperature at 2m (deg C)
- WS50M: Wind speed at 50m (m/s)
- ALLSKY_SFC_SW_DWN: Solar irradiance (Wh/m^2 / W/m^2)
- PRECTOTCORR: Precipitation corrected (mm/hr) for flood/storm scenarios
"""

import os
import json
import urllib.request
import pandas as pd
import numpy as np

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

SCENARIOS = {
    "texas_freeze": {
        "name": "Texas Winter Storm Uri (Feb 2021)",
        "hazard_type": "Extreme Freeze",
        "region": "Austin, TX",
        "lat": 30.2672,
        "lon": -97.7431,
        "start": "20210201",
        "end": "20210228",
        "cache_file": "texas_feb2021_hourly.csv",
    },
    "phoenix_heatwave": {
        "name": "Phoenix Extreme Heatwave (Jul 2023)",
        "hazard_type": "Extreme Heatwave",
        "region": "Phoenix, AZ",
        "lat": 33.4484,
        "lon": -112.0740,
        "start": "20230701",
        "end": "20230731",
        "cache_file": "phoenix_jul2023_hourly.csv",
    },
    "houston_harvey": {
        "name": "Houston Hurricane Harvey (Aug 2017)",
        "hazard_type": "Windstorm & Flood",
        "region": "Houston, TX",
        "lat": 29.7604,
        "lon": -95.3698,
        "start": "20170801",
        "end": "20170831",
        "cache_file": "houston_aug2017_hourly.csv",
    },
}


def fetch_nasa_power_data(
    lat=30.2672,
    lon=-97.7431,
    start="20210201",
    end="20210228",
    cache_file="texas_feb2021_hourly.csv",
    include_precip=False,
):
    """
    Fetches hourly NASA POWER climate data for the specified coordinates and time range.
    Caches to disk as CSV.
    """
    os.makedirs(DATA_DIR, exist_ok=True)
    cache_path = os.path.join(DATA_DIR, cache_file)

    if os.path.exists(cache_path):
        df = pd.read_csv(cache_path)
        df['datetime'] = pd.to_datetime(df['datetime'])
        if 'precip_mm_hr' not in df.columns:
            df['precip_mm_hr'] = 0.0
        print(f"[DataLoader] Loading cached climate data from {cache_path}")
        return df

    print(f"[DataLoader] Querying NASA POWER API for lat={lat}, lon={lon}, {start} to {end}...")
    params = "T2M,WS50M,ALLSKY_SFC_SW_DWN,PRECTOTCORR" if include_precip else "T2M,WS50M,ALLSKY_SFC_SW_DWN"
    url = (
        f"https://power.larc.nasa.gov/api/temporal/hourly/point?"
        f"parameters={params}&community=RE&longitude={lon}&latitude={lat}&"
        f"start={start}&end={end}&format=JSON"
    )
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode('utf-8'))

    prop = data['properties']['parameter']
    timestamps = list(prop['T2M'].keys())

    df = pd.DataFrame({
        'timestamp_str': timestamps,
        'temperature_c': [prop['T2M'][ts] for ts in timestamps],
        'wind_speed_50m': [prop['WS50M'][ts] for ts in timestamps],
        'irradiance_wm2': [max(0.0, prop['ALLSKY_SFC_SW_DWN'][ts]) for ts in timestamps],
        'precip_mm_hr': [max(0.0, prop['PRECTOTCORR'][ts]) for ts in timestamps] if include_precip else [0.0] * len(timestamps),
    })
    df['datetime'] = pd.to_datetime(df['timestamp_str'], format='%Y%m%d%H')
    df.to_csv(cache_path, index=False)
    print(f"[DataLoader] Successfully saved {len(df)} hourly records to {cache_path}")
    return df


def load_scenario(scenario_key="texas_freeze"):
    """Loads both stress and counterfactual baseline DataFrames for a named hazard scenario."""
    cfg = SCENARIOS[scenario_key]
    df_stress = fetch_nasa_power_data(
        lat=cfg["lat"],
        lon=cfg["lon"],
        start=cfg["start"],
        end=cfg["end"],
        cache_file=cfg["cache_file"],
        include_precip=(scenario_key != "texas_freeze"),
    )
    df_base = generate_baseline_data(df_stress, scenario_key=scenario_key)
    return cfg, df_base, df_stress


def generate_baseline_data(stress_df, scenario_key="texas_freeze"):
    """
    Constructs a deterministic, non-disaster seasonal counterfactual baseline
    matched to the geography and calendar month of each scenario.
    """
    df_base = stress_df.copy()
    np.random.seed(42)
    hours = np.arange(len(df_base))
    df_base['precip_mm_hr'] = 0.0

    if scenario_key == "texas_freeze":
        diurnal_temp = 14.0 + 5.0 * np.sin(2 * np.pi * (hours - 9) / 24) + np.random.normal(0, 1.5, len(df_base))
        df_base['temperature_c'] = np.clip(diurnal_temp, 5.0, 26.0)
        df_base['wind_speed_50m'] = np.clip(stress_df['wind_speed_50m'] * 0.85 + 2.0, 2.0, 14.0)
        df_base['irradiance_wm2'] = np.maximum(
            stress_df['irradiance_wm2'],
            500.0 * np.maximum(0, np.sin(2 * np.pi * (hours - 6) / 24))
        )
    elif scenario_key == "phoenix_heatwave":
        # Normal temperate baseline (~24-34C) without 45C+ heat-dome thermal derating
        diurnal_temp = 29.0 + 5.0 * np.sin(2 * np.pi * (hours - 9) / 24) + np.random.normal(0, 1.2, len(df_base))
        df_base['temperature_c'] = np.clip(diurnal_temp, 20.0, 35.0)
        df_base['wind_speed_50m'] = stress_df['wind_speed_50m'].copy()
        df_base['irradiance_wm2'] = stress_df['irradiance_wm2'].copy()
    elif scenario_key == "houston_harvey":
        # Normal calm August without hurricane gusts, flood inundation, or multi-day storm blackout
        diurnal_temp = 28.0 + 4.0 * np.sin(2 * np.pi * (hours - 9) / 24) + np.random.normal(0, 1.0, len(df_base))
        df_base['temperature_c'] = np.clip(diurnal_temp, 22.0, 34.0)
        df_base['wind_speed_50m'] = np.clip(np.minimum(stress_df['wind_speed_50m'], 10.5) * 0.9 + 1.5, 3.0, 11.5)
        df_base['irradiance_wm2'] = np.maximum(
            stress_df['irradiance_wm2'],
            680.0 * np.maximum(0, np.sin(2 * np.pi * (hours - 6) / 24))
        )
    else:
        raise ValueError(f"Unknown scenario_key: {scenario_key}")

    return df_base


if __name__ == "__main__":
    for key in SCENARIOS:
        cfg, df_b, df_s = load_scenario(key)
        print(f"{cfg['name']}: {len(df_s)}h | T=[{df_s['temperature_c'].min():.1f}, {df_s['temperature_c'].max():.1f}]C | "
              f"MaxWind={df_s['wind_speed_50m'].max():.1f}m/s | TotalPrecip={df_s['precip_mm_hr'].sum():.1f}mm")
