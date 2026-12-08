"""
Main Runner for Module 1 & Module 2:
Executes the reproducible pipeline:
Climate Data -> Physical Degradation Simulation -> DCF Valuation -> Risk Metrics -> Oracle JSON Output
"""

import os
import json
import matplotlib.pyplot as plt
import pandas as pd
import numpy as np

from data_loader import fetch_nasa_power_data, generate_baseline_data
from physical_models import WindFarmModel, SolarFarmModel, TransitFleetModel
from dcf_valuation import PortfolioDCFEngine

OUTPUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "output")

def run_stress_test_pipeline():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    print("=" * 70)
    print("MSBD5017 RWA Portfolio Climate Stress Testing Pipeline")
    print("Scenario: Texas 2021 Winter Storm Uri vs Baseline Climate")
    print("=" * 70)

    # 1. Fetch & Prepare Climate Data
    print("\n[Step 1/4] Loading Climate Datasets...")
    df_stress_weather = fetch_nasa_power_data()
    df_base_weather = generate_baseline_data(df_stress_weather)
    print(f"Loaded {len(df_stress_weather)} hours of hourly weather data.")
    print(f"Stress Min Temp: {df_stress_weather['temperature_c'].min():.2f} °C, Max Wind: {df_stress_weather['wind_speed_50m'].max():.2f} m/s")

    # 2. Run Physical Models for all 3 assets
    print("\n[Step 2/4] Executing Physical Models for Wind, Solar, and Transit...")
    wind_model = WindFarmModel()
    solar_model = SolarFarmModel()
    transit_model = TransitFleetModel()

    # Stress simulations
    df_wind_stress = wind_model.simulate(df_stress_weather)
    df_solar_stress = solar_model.simulate(df_stress_weather)
    df_transit_stress = transit_model.simulate(df_stress_weather)

    # Baseline simulations
    df_wind_base = wind_model.simulate(df_base_weather)
    df_solar_base = solar_model.simulate(df_base_weather)
    df_transit_base = transit_model.simulate(df_base_weather)

    print("Physical simulation complete.")
    print(f"Wind Output - Base: {df_wind_base['wind_actual_mw'].sum():,.1f} MWh | Stress: {df_wind_stress['wind_actual_mw'].sum():,.1f} MWh (Loss: {(1 - df_wind_stress['wind_actual_mw'].sum()/df_wind_base['wind_actual_mw'].sum())*100:.1f}%)")
    print(f"Solar Output - Base: {df_solar_base['solar_actual_mw'].sum():,.1f} MWh | Stress: {df_solar_stress['solar_actual_mw'].sum():,.1f} MWh (Loss: {(1 - df_solar_stress['solar_actual_mw'].sum()/df_solar_base['solar_actual_mw'].sum())*100:.1f}%)")
    print(f"Transit Delivered - Base: {df_transit_base['transit_delivered_km'].sum():,.1f} km | Stress: {df_transit_stress['transit_delivered_km'].sum():,.1f} km (Loss: {(1 - df_transit_stress['transit_delivered_km'].sum()/df_transit_base['transit_delivered_km'].sum())*100:.1f}%)")

    # 3. DCF Financial Valuation & Risk Metrics
    print("\n[Step 3/4] Performing DCF Valuation & Portfolio Risk Metrics...")
    dcf_engine = PortfolioDCFEngine(annual_wacc=0.075)

    cf_daily_base = dcf_engine.compute_daily_cash_flows(
        df_base_weather, df_wind_base, df_solar_base, df_transit_base
    )
    cf_daily_stress = dcf_engine.compute_daily_cash_flows(
        df_stress_weather, df_wind_stress, df_solar_stress, df_transit_stress
    )

    risk_results = dcf_engine.evaluate_stress_risk(cf_daily_base, cf_daily_stress)

    print("\n" + "=" * 55)
    print("         EXECUTIVE VALUATION & STRESS REPORT")
    print("=" * 55)
    print(f"Portfolio Base NAV        : ${risk_results['nav_base']:,.2f}")
    print(f"Portfolio Stress NAV      : ${risk_results['nav_stress']:,.2f}")
    print(f"Total Enterprise NAV Loss : {risk_results['nav_loss_percent']:.2f}%")
    print(f"Period Cash Flow (Base)   : ${risk_results['cf_base_period']:,.2f}")
    print(f"Period Cash Flow (Stress) : ${risk_results['cf_stress_period']:,.2f}")
    print(f"Operational Yield Loss    : {risk_results['cf_loss_percent']:.2f}%")
    print(f"Cumulative Cash Deficit   : ${risk_results['total_cash_deficit']:,.2f}")
    print(f"Maximum Drawdown (MDD)    : {risk_results['max_drawdown']*100:.2f}%")
    print(f"Triggered Risk Rating     : Tier {risk_results['risk_tier']} ({risk_results['tier_name']})")
    print(f"Adjusted Yield Dividend   : {risk_results['suggested_payout_ratio']*100:.1f}% of baseline")
    print("-" * 55)
    print("Asset Level Cash Flow Breakdown (Feb 2021):")
    for asset, details in risk_results['asset_breakdown'].items():
        loss_pct = (1.0 - details['cf_stress'] / details['cf_base']) * 100 if details['cf_base'] > 0 else 0
        print(f" - {asset.capitalize():7s}: Base CF=${details['cf_base']:,.0f} | Stress CF=${details['cf_stress']:,.0f} | Yield Cut={loss_pct:.1f}%")

    # 4. Export Oracle Payload JSON
    print("\n[Step 4/4] Generating Oracle Payload & Plotting Figures...")
    oracle_payload = {
        "roundId": 1,
        "scenario": "Texas_2021_Uri_ColdWave",
        "timestamp": int(pd.to_datetime("2021-02-28 23:59:59").timestamp()),
        "portfolioNavBaseUsd": round(risk_results['nav_base'], 2),
        "portfolioNavStressUsd": round(risk_results['nav_stress'], 2),
        "navLossBps": int(round(risk_results['nav_loss_ratio'] * 10000)),
        "cfLossBps": int(round(risk_results['cf_loss_ratio'] * 10000)), # basis points (e.g. 4820 = 48.20%)
        "riskTier": risk_results['risk_tier'],
        "payoutRatioBps": int(round(risk_results['suggested_payout_ratio'] * 10000)), # e.g. 5180 = 51.80%
        "maxDrawdownBps": int(round(risk_results['max_drawdown'] * 10000)),
        "totalDeficitUsd": round(risk_results['total_cash_deficit'], 2),
        "signatureWitness": "SimulationEngine_v1.0_Deterministic"
    }

    json_path = os.path.join(OUTPUT_DIR, "oracle_stress_report.json")
    with open(json_path, "w") as f:
        json.dump(oracle_payload, f, indent=2)
    print(f"Oracle payload written to {json_path}")

    # Plot Multi-panel Visual Analysis
    fig, axes = plt.subplots(3, 1, figsize=(11, 10), sharex=True)
    dates = pd.to_datetime(cf_daily_base['date'])

    # Subplot 1: Ambient Temperature vs Wind & Solar Loss
    axes[0].plot(dates, cf_daily_stress.index, alpha=0) # dummy for x-axis
    ax0_twin = axes[0].twinx()
    axes[0].plot(dates, cf_daily_base['cf_portfolio'] / 1e3, label='Base Daily CF ($k)', color='#2ca02c', lw=2)
    axes[0].plot(dates, cf_daily_stress['cf_portfolio'] / 1e3, label='Stress Daily CF ($k)', color='#d62728', lw=2)
    axes[0].set_ylabel("Portfolio CF ($k/day)")
    axes[0].legend(loc="upper left")
    axes[0].grid(True, linestyle="--", alpha=0.5)
    axes[0].set_title("Portfolio Climate Stress Testing: Texas 2021 Winter Storm Uri", fontsize=14, fontweight='bold')

    # Subplot 2: Asset-Specific Cash Flows under Stress
    axes[1].plot(dates, cf_daily_stress['cf_wind'] / 1e3, label='Wind Farm CF ($k)', color='#1f77b4')
    axes[1].plot(dates, cf_daily_stress['cf_solar'] / 1e3, label='Solar Plant CF ($k)', color='#ff7f0e')
    axes[1].plot(dates, cf_daily_stress['cf_transit'] / 1e3, label='Green Transit CF ($k)', color='#9467bd')
    axes[1].axhline(0, color='black', lw=0.8, linestyle='--')
    axes[1].set_ylabel("Asset Daily CF ($k/day)")
    axes[1].legend(loc="upper left")
    axes[1].grid(True, linestyle="--", alpha=0.5)

    # Subplot 3: Cumulative Deficit & Drawdown
    cum_deficit = np.cumsum(np.maximum(0.0, cf_daily_base['cf_portfolio'].values - cf_daily_stress['cf_portfolio'].values)) / 1e3
    axes[2].fill_between(dates, 0, cum_deficit, color='#d62728', alpha=0.3, label='Cumulative Cash Deficit ($k)')
    axes[2].plot(dates, cum_deficit, color='#d62728', lw=1.5)
    axes[2].set_ylabel("Cum. Deficit ($k)")
    axes[2].set_xlabel("Date (February 2021)")
    axes[2].legend(loc="upper left")
    axes[2].grid(True, linestyle="--", alpha=0.5)

    plt.tight_layout()
    plot_path = os.path.join(OUTPUT_DIR, "stress_test_analysis.png")
    plt.savefig(plot_path, dpi=200)
    plt.close()
    print(f"Analysis figures saved to {plot_path}")
    print("\nPipeline execution complete successfully!")

if __name__ == "__main__":
    run_stress_test_pipeline()
