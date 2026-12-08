"""
Module 1 Physical Models:
Transparent, standard engineering models for:
1. WindFarmModel (IEC 61400-12 power curve + icing trip + downtime lag)
2. SolarFarmModel (PVWatts/King cell temp + NOCT derating + snow/ice blanketing)
3. TransitFleetModel (EV battery thermal derating + HVAC surge + fleet availability)
"""

import numpy as np
import pandas as pd

class WindFarmModel:
    """
    100 MW Wind Farm
    Turbines: 40 x 2.5 MW turbines
    """
    def __init__(self, capacity_mw=100.0, v_in=3.0, v_rated=12.0, v_out=25.0):
        self.capacity_mw = capacity_mw
        self.v_in = v_in
        self.v_rated = v_rated
        self.v_out = v_out

    def power_curve(self, wind_speed):
        """Standard IEC cubic power curve"""
        v = np.asarray(wind_speed)
        p = np.zeros_like(v, dtype=float)
        
        # Region 2: Partial load (cubic ramp)
        mask_ramp = (v >= self.v_in) & (v < self.v_rated)
        p[mask_ramp] = self.capacity_mw * (v[mask_ramp]**3 - self.v_in**3) / (self.v_rated**3 - self.v_in**3)
        
        # Region 3: Rated power
        mask_rated = (v >= self.v_rated) & (v <= self.v_out)
        p[mask_rated] = self.capacity_mw
        
        # Region 4: Storm cut-out (v > v_out) -> 0 MW
        return p

    def simulate(self, df_weather):
        """
        Simulates hourly wind generation (MWh) under weather conditions,
        incorporating temperature-induced blade icing and emergency shutdowns.
        """
        speeds = df_weather['wind_speed_50m'].values
        temps = df_weather['temperature_c'].values
        precip = df_weather['precip_mm_hr'].values if 'precip_mm_hr' in df_weather.columns else np.zeros(len(speeds))
        n = len(speeds)
        
        ideal_p = self.power_curve(speeds)
        actual_p = np.zeros(n, dtype=float)
        icing_status = np.zeros(n, dtype=float) # 0 = normal, 1 = partial derate, 2 = trip/locked
        downtime_hours = np.zeros(n, dtype=float)
        
        cooldown_counter = 0 # post-freeze / post-storm recovery timer (hours)
        
        for i in range(n):
            t = temps[i]
            v = speeds[i]
            pr = precip[i]
            
            if t < -5.0:
                # Severe freeze: blade icing imbalance trip
                icing_status[i] = 2.0
                actual_p[i] = 0.0
                downtime_hours[i] = 1.0
                cooldown_counter = 8 # requires 8 hours above 0C to de-ice and inspect
            elif t < 0.0:
                # Moderate freeze: aerodynamic degradation
                if cooldown_counter > 0:
                    icing_status[i] = 2.0
                    actual_p[i] = 0.0
                    downtime_hours[i] = 1.0
                else:
                    icing_status[i] = 1.0
                    actual_p[i] = ideal_p[i] * 0.50 # 50% power derating
                    downtime_hours[i] = 0.5
            elif (v > 12.0 and pr > 2.0) or pr > 15.0:
                # Hurricane / severe convective windstorm gust cut-out & flood access lockout
                icing_status[i] = 2.0
                actual_p[i] = 0.0
                downtime_hours[i] = 1.0
                cooldown_counter = 6
            elif t > 42.0:
                # Extreme heatwave: low air density + gearbox thermal curtailment
                rho_factor = 288.15 / (t + 273.15)
                icing_status[i] = 1.0
                actual_p[i] = ideal_p[i] * rho_factor * 0.65
                downtime_hours[i] = 0.35
            elif t > 38.0:
                # High heat air density reduction
                rho_factor = 288.15 / (t + 273.15)
                actual_p[i] = ideal_p[i] * rho_factor
                downtime_hours[i] = 0.0
            else:
                # Normal temperature band
                if cooldown_counter > 0:
                    cooldown_counter -= 1
                    icing_status[i] = 1.0
                    actual_p[i] = ideal_p[i] * 0.40 # warming up / inspection phase
                    downtime_hours[i] = 0.5
                else:
                    icing_status[i] = 0.0
                    actual_p[i] = ideal_p[i]
                    downtime_hours[i] = 0.0
                    
        return pd.DataFrame({
            'wind_ideal_mw': ideal_p,
            'wind_actual_mw': actual_p,
            'wind_icing_state': icing_status,
            'wind_downtime_hr': downtime_hours
        })


class SolarFarmModel:
    """
    50 MWp Solar Photovoltaic Plant
    Standard silicon modules with inverter clipping and snow/ice cover derating.
    """
    def __init__(self, capacity_mw=50.0, noct=45.0, gamma=-0.004, inv_eff=0.96):
        self.capacity_mw = capacity_mw
        self.noct = noct
        self.gamma = gamma
        self.inv_eff = inv_eff

    def simulate(self, df_weather):
        """
        Simulates hourly PV output (MWh) considering cell temperature efficiency
        and snow/ice blanketing attenuation.
        """
        irradiance = df_weather['irradiance_wm2'].values # W/m^2
        ambient_temp = df_weather['temperature_c'].values
        precip = df_weather['precip_mm_hr'].values if 'precip_mm_hr' in df_weather.columns else np.zeros(len(irradiance))
        precip_24h = pd.Series(precip).rolling(24, min_periods=1).sum().values
        n = len(irradiance)
        
        # Evans cell temperature formula
        t_cell = ambient_temp + irradiance * ((self.noct - 20.0) / 800.0)
        
        # Temperature derating factor
        temp_factor = np.clip(1.0 + self.gamma * (t_cell - 25.0), 0.70, 1.15)
        
        # Ideal DC output
        ideal_dc_mw = self.capacity_mw * (irradiance / 1000.0) * temp_factor
        ideal_ac_mw = np.minimum(self.capacity_mw, ideal_dc_mw * self.inv_eff)
        
        actual_ac_mw = np.zeros(n, dtype=float)
        snow_cover = np.zeros(n, dtype=float)
        thaw_timer = 0
        
        for i in range(n):
            t = ambient_temp[i]
            irr = irradiance[i]
            p24 = precip_24h[i]
            
            if t < 0.0 and irr < 350.0:
                # Freezing rain / snow event
                snow_cover[i] = 0.85 # 85% panel obscured
                actual_ac_mw[i] = ideal_ac_mw[i] * (1.0 - snow_cover[i])
                thaw_timer = 12 # hours needed to melt after thaw
            elif t < 0.0:
                # Cold but daytime sun
                snow_cover[i] = 0.60
                actual_ac_mw[i] = ideal_ac_mw[i] * (1.0 - snow_cover[i])
            elif p24 > 80.0:
                # Severe flood inundation: inverter safety shutdown
                snow_cover[i] = 0.80
                actual_ac_mw[i] = ideal_ac_mw[i] * 0.20
                thaw_timer = 8
            elif t > 42.0:
                # Extreme heatwave: inverter thermal throttling
                snow_cover[i] = 0.18
                actual_ac_mw[i] = ideal_ac_mw[i] * 0.82
            else:
                if thaw_timer > 0:
                    thaw_timer -= 1
                    snow_cover[i] = 0.30
                    actual_ac_mw[i] = ideal_ac_mw[i] * (1.0 - snow_cover[i])
                else:
                    snow_cover[i] = 0.0
                    actual_ac_mw[i] = ideal_ac_mw[i]
                    
        return pd.DataFrame({
            'solar_ideal_mw': ideal_ac_mw,
            'solar_actual_mw': actual_ac_mw,
            'solar_snow_cover': snow_cover,
            'solar_t_cell': t_cell
        })


class TransitFleetModel:
    """
    Urban Green Transit: 200 Electric Buses
    Models battery thermal derating and cabin heating HVAC energy surge,
    translating to fleet availability factor and lost revenue service trips.
    """
    def __init__(self, fleet_size=200, daily_km_per_bus=192.0, base_kwh_per_km=1.2):
        self.fleet_size = fleet_size
        self.daily_km_per_bus = daily_km_per_bus
        self.base_kwh_per_km = base_kwh_per_km
        self.total_scheduled_km_day = fleet_size * daily_km_per_bus # 38,400 km/day

    def simulate(self, df_weather):
        """
        Simulates hourly fleet operational service delivery.
        Extreme cold increases HVAC heating consumption and reduces battery capacity,
        forcing extra charging pauses and reducing operating fleet availability.
        """
        ambient_temp = df_weather['temperature_c'].values
        n = len(ambient_temp)
        
        # Hourly scheduled km baseline (operating 16 hours/day, 06:00 to 22:00)
        hours = df_weather['datetime'].dt.hour.values
        is_operating_hour = (hours >= 6) & (hours < 22)
        scheduled_km_hr = np.where(is_operating_hour, self.total_scheduled_km_day / 16.0, 0.0)
        
        # Battery usable capacity retention factor (Arrhenius curve proxy)
        # At 20C -> 1.0, At 0C -> 0.73, At -10C -> 0.60 (clipped); extreme heat >40C thermal throttling
        cold_retention = np.clip(1.0 - 0.015 * np.maximum(0.0, 18.0 - ambient_temp), 0.60, 1.0)
        heat_retention = np.clip(1.0 - 0.025 * np.maximum(0.0, ambient_temp - 38.0), 0.75, 1.0)
        cap_retention = np.minimum(cold_retention, heat_retention)
        
        # Energy consumption per km (heating load surge in cold, AC cooling load surge in heatwave >35C)
        hvac_cold_penalty = np.maximum(0.0, 0.06 * (18.0 - ambient_temp))
        hvac_heat_penalty = np.maximum(0.0, 0.055 * (ambient_temp - 35.0))
        kwh_per_km = self.base_kwh_per_km + hvac_cold_penalty + hvac_heat_penalty
        
        # Availability Factor A_t: ratio of baseline range to stress range
        range_stress_ratio = cap_retention / (kwh_per_km / self.base_kwh_per_km)
        availability_factor = np.clip(range_stress_ratio, 0.40, 1.0)
        
        # Severe freeze (< -5C): road freezing & auxiliary failures
        extreme_mask = ambient_temp < -5.0
        availability_factor[extreme_mask] = np.minimum(availability_factor[extreme_mask], 0.50)

        # Severe flood / hurricane inundation (24h rolling rainfall > 50mm): municipal bus suspension
        precip = df_weather['precip_mm_hr'].values if 'precip_mm_hr' in df_weather.columns else np.zeros(n)
        precip_24h = pd.Series(precip).rolling(24, min_periods=1).sum().values
        flood_mask = precip_24h > 50.0
        availability_factor[flood_mask] = np.minimum(availability_factor[flood_mask], 0.20)
        
        actual_delivered_km_hr = scheduled_km_hr * availability_factor
        lost_service_ratio = np.where(is_operating_hour, 1.0 - availability_factor, 0.0)
        
        return pd.DataFrame({
            'transit_scheduled_km': scheduled_km_hr,
            'transit_delivered_km': actual_delivered_km_hr,
            'transit_availability': availability_factor,
            'transit_lost_ratio': lost_service_ratio,
            'transit_kwh_per_km': kwh_per_km
        })
