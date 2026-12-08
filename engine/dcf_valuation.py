"""
Module 2 Financial Model:
Discounted Cash Flow (DCF) Valuation & Quantitative Risk Rating Engine
Explicitly models:
- Revenue from power purchase agreements (PPA) / transit ticket+subsidy
- Operating expenses (OpEx)
- Downtime losses & emergency shock repair costs
- Net Asset Value (NAV) discounted at WACC
- Quantitative Risk Metrics: NAV Loss Ratio, Maximum Drawdown (MDD), Total Deficit, Risk Tier
"""

import numpy as np
import pandas as pd

class PortfolioDCFEngine:
    def __init__(self, annual_wacc=0.075):
        """
        annual_wacc: Weighted Average Cost of Capital (default 7.5%)
        """
        self.annual_wacc = annual_wacc
        self.daily_discount_rate = (1.0 + annual_wacc)**(1.0 / 365.0) - 1.0

        # Asset Parameters
        # 1. Wind (100 MW)
        self.wind_ppa_price = 45.0          # $/MWh
        self.wind_daily_opex = 15000.0      # $/day base maintenance
        self.wind_repair_cost_per_hr = 600.0# $/hr icing downtime repair & de-icing
        self.wind_capex_base = 120_000_000.0# $120M asset base value

        # 2. Solar (50 MWp)
        self.solar_ppa_price = 50.0         # $/MWh
        self.solar_daily_opex = 6000.0      # $/day base maintenance
        self.solar_snow_clear_day = 4000.0  # $/day emergency snow clearing cost
        self.solar_capex_base = 50_000_000.0# $50M asset base value

        # 3. Transit (200 E-buses)
        self.transit_rev_per_km = 1.60      # $/km farebox + green subsidy
        self.transit_daily_opex = 32000.0   # $/day drivers, depot, fixed maintenance
        self.elec_price_kwh = 0.12          # $/kWh grid charging price
        self.transit_emergency_day = 8000.0 # $/day cold weather emergency towing & defrost
        self.transit_capex_base = 60_000_000.0 # $60M fleet asset value

        # Portfolio Capital Weights
        total_capex = self.wind_capex_base + self.solar_capex_base + self.transit_capex_base
        self.weights = {
            'wind': self.wind_capex_base / total_capex,     # ~52.17%
            'solar': self.solar_capex_base / total_capex,   # ~21.74%
            'transit': self.transit_capex_base / total_capex# ~26.09%
        }

    def compute_daily_cash_flows(self, df_weather, df_wind, df_solar, df_transit):
        """
        Aggregates hourly simulation into daily cash flows for each asset.
        """
        df = pd.DataFrame({
            'date': df_weather['datetime'].dt.date,
            'wind_actual_mwh': df_wind['wind_actual_mw'],
            'wind_downtime_hr': df_wind['wind_downtime_hr'],
            'solar_actual_mwh': df_solar['solar_actual_mw'],
            'solar_snow_cover': df_solar['solar_snow_cover'],
            'transit_delivered_km': df_transit['transit_delivered_km'],
            'transit_kwh_per_km': df_transit['transit_kwh_per_km'],
            'temp_c_min': df_weather['temperature_c'],
            'temp_c_max': df_weather['temperature_c'],
            'precip_mm': df_weather['precip_mm_hr'] if 'precip_mm_hr' in df_weather.columns else 0.0
        })

        daily = df.groupby('date').agg({
            'wind_actual_mwh': 'sum',
            'wind_downtime_hr': 'sum',
            'solar_actual_mwh': 'sum',
            'solar_snow_cover': 'mean',
            'transit_delivered_km': 'sum',
            'transit_kwh_per_km': 'mean',
            'temp_c_min': 'min',
            'temp_c_max': 'max',
            'precip_mm': 'sum'
        }).reset_index()

        # 1. Wind Daily CF
        wind_rev = daily['wind_actual_mwh'] * self.wind_ppa_price
        wind_shock_cost = daily['wind_downtime_hr'] * self.wind_repair_cost_per_hr
        wind_cf = wind_rev - self.wind_daily_opex - wind_shock_cost

        # 2. Solar Daily CF
        solar_rev = daily['solar_actual_mwh'] * self.solar_ppa_price
        solar_shock_cost = np.where((daily['solar_snow_cover'] > 0.2) | (daily['precip_mm'] > 50.0), self.solar_snow_clear_day, 0.0)
        solar_cf = solar_rev - self.solar_daily_opex - solar_shock_cost

        # 3. Transit Daily CF
        transit_rev = daily['transit_delivered_km'] * self.transit_rev_per_km
        transit_elec_cost = daily['transit_delivered_km'] * daily['transit_kwh_per_km'] * self.elec_price_kwh
        is_transit_emergency = (daily['temp_c_min'] < 0.0) | (daily['temp_c_max'] > 45.5) | (daily['precip_mm'] > 50.0)
        transit_shock_cost = np.where(is_transit_emergency, self.transit_emergency_day, 0.0)
        transit_cf = transit_rev - self.transit_daily_opex - transit_elec_cost - transit_shock_cost

        daily_cf = pd.DataFrame({
            'date': daily['date'],
            'cf_wind': wind_cf,
            'cf_solar': solar_cf,
            'cf_transit': transit_cf,
            'cf_portfolio': (wind_cf * self.weights['wind'] +
                             solar_cf * self.weights['solar'] +
                             transit_cf * self.weights['transit'])
        })

        return daily_cf

    def calculate_nav(self, daily_cf, is_stress=False):
        """
        Discounted Cash Flow (DCF) valuation over the evaluation horizon.
        NAV = sum(CF_t / (1 + r_d)^t) + PV(Terminal Asset Base)
        """
        n_days = len(daily_cf)
        discount_factors = 1.0 / ((1.0 + self.daily_discount_rate) ** np.arange(1, n_days + 1))

        # Sum of discounted period cash flows
        pv_wind_cf = np.sum(daily_cf['cf_wind'].values * discount_factors)
        pv_solar_cf = np.sum(daily_cf['cf_solar'].values * discount_factors)
        pv_transit_cf = np.sum(daily_cf['cf_transit'].values * discount_factors)

        # Terminal Asset Value (reflecting capital base less any severe irreversible wear)
        # In stress, battery thermal cycle and mechanical freeze incur ~1.5% long-term asset impairment
        impairment_factor = 0.985 if is_stress else 1.0
        tv_discount = 1.0 / ((1.0 + self.daily_discount_rate) ** n_days)

        nav_wind = pv_wind_cf + (self.wind_capex_base * impairment_factor) * tv_discount
        nav_solar = pv_solar_cf + (self.solar_capex_base * impairment_factor) * tv_discount
        nav_transit = pv_transit_cf + (self.transit_capex_base * impairment_factor) * tv_discount

        nav_portfolio = (nav_wind * self.weights['wind'] +
                         nav_solar * self.weights['solar'] +
                         nav_transit * self.weights['transit'])

        return {
            'nav_wind': nav_wind,
            'nav_solar': nav_solar,
            'nav_transit': nav_transit,
            'nav_portfolio': nav_portfolio,
            'pv_cf_portfolio': np.sum(daily_cf['cf_portfolio'].values * discount_factors)
        }

    def evaluate_stress_risk(self, daily_cf_base, daily_cf_stress):
        """
        Calculates quantitative risk metrics comparing baseline and stress runs.
        """
        val_base = self.calculate_nav(daily_cf_base, is_stress=False)
        val_stress = self.calculate_nav(daily_cf_stress, is_stress=True)

        nav_base = val_base['nav_portfolio']
        nav_stress = val_stress['nav_portfolio']

        # 1. Total Enterprise NAV Loss Ratio (Capital + Discounted CF)
        nav_loss_ratio = (nav_base - nav_stress) / nav_base

        # 2. Operating Cash Flow (Yield) Deficit Ratio for the evaluation period
        total_cf_base = np.sum(daily_cf_base['cf_portfolio'].values)
        total_cf_stress = np.sum(daily_cf_stress['cf_portfolio'].values)
        cf_loss_ratio = max(0.0, (total_cf_base - total_cf_stress) / total_cf_base) if total_cf_base > 0 else 0.0

        # 3. Cash Deficit / Cumulative Loss during the stress event
        cf_deficit = np.maximum(0.0, daily_cf_base['cf_portfolio'].values - daily_cf_stress['cf_portfolio'].values)
        total_cash_deficit = np.sum(cf_deficit)

        # 4. Maximum Drawdown of daily portfolio cash flow
        cum_cf_stress = np.cumsum(daily_cf_stress['cf_portfolio'].values)
        peak = np.maximum.accumulate(cum_cf_stress)
        drawdowns = (peak - cum_cf_stress) / np.where(peak > 0, peak, 1.0)
        mdd = np.max(drawdowns) if len(drawdowns) > 0 else 0.0

        # 5. Risk Tier & Smart Contract Payout Rule (Driven by Operating Yield Impact)
        # Tier 1 (Normal): CF Loss < 15% -> 100% payout
        # Tier 2 (Moderate Stress): 15% <= CF Loss < 40% -> proportional haircut
        # Tier 3 (Severe Stress): CF Loss >= 40% -> severe haircut / freeze
        if cf_loss_ratio < 0.15:
            risk_tier = 1
            tier_name = "Low Risk (Normal)"
            suggested_payout_ratio = 1.00 # 100% payout
        elif cf_loss_ratio < 0.40:
            risk_tier = 2
            tier_name = "Moderate Stress"
            suggested_payout_ratio = max(0.40, 1.0 - cf_loss_ratio) # Haircut proportional to yield shock
        else:
            risk_tier = 3
            tier_name = "High Stress (Alert)"
            suggested_payout_ratio = 0.35 # Heavy dividend cut / freeze distribution to reserves

        return {
            'nav_base': nav_base,
            'nav_stress': nav_stress,
            'nav_loss_ratio': float(nav_loss_ratio),
            'nav_loss_percent': float(nav_loss_ratio * 100.0),
            'cf_base_period': float(total_cf_base),
            'cf_stress_period': float(total_cf_stress),
            'cf_loss_ratio': float(cf_loss_ratio),
            'cf_loss_percent': float(cf_loss_ratio * 100.0),
            'total_cash_deficit': float(total_cash_deficit),
            'max_drawdown': float(mdd),
            'risk_tier': risk_tier,
            'tier_name': tier_name,
            'suggested_payout_ratio': float(suggested_payout_ratio),
            'asset_breakdown': {
                'wind': {
                    'nav_base': val_base['nav_wind'],
                    'nav_stress': val_stress['nav_wind'],
                    'cf_base': float(np.sum(daily_cf_base['cf_wind'])),
                    'cf_stress': float(np.sum(daily_cf_stress['cf_wind'])),
                    'loss_ratio': (val_base['nav_wind'] - val_stress['nav_wind']) / val_base['nav_wind']
                },
                'solar': {
                    'nav_base': val_base['nav_solar'],
                    'nav_stress': val_stress['nav_solar'],
                    'cf_base': float(np.sum(daily_cf_base['cf_solar'])),
                    'cf_stress': float(np.sum(daily_cf_stress['cf_solar'])),
                    'loss_ratio': (val_base['nav_solar'] - val_stress['nav_solar']) / val_base['nav_solar']
                },
                'transit': {
                    'nav_base': val_base['nav_transit'],
                    'nav_stress': val_stress['nav_transit'],
                    'cf_base': float(np.sum(daily_cf_base['cf_transit'])),
                    'cf_stress': float(np.sum(daily_cf_stress['cf_transit'])),
                    'loss_ratio': (val_base['nav_transit'] - val_stress['nav_transit']) / val_base['nav_transit']
                }
            }
        }
