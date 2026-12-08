# Climate Stress Testing for Tokenized Green RWA Yield Pools

**MSBD5017 (Introduction to Blockchain Technology) — Track 3: Token**  
**Team:** ZHOU Songlun, GUO Hongcheng, HUANG Yifan

An end-to-end, reproducible climate risk governance pipeline for a **$230M Tokenized Green RWA portfolio** (100 MW Wind Farm, 50 MWp Solar Plant, and 200 Urban Electric Buses). Instead of relying on opaque black-box machine learning, the system translates **public hourly NASA POWER weather data** through **transparent engineering and Discounted Cash Flow (DCF) models** into an on-chain, stake-secured oracle verdict that automatically adjusts token dividends and locks emergency reserves during extreme climate events.

---

## System Architecture

```text
Public Weather (NASA POWER API)
        │  Hourly T2M, WS50M, Irradiance, Precipitation
        ▼
Off-Chain Physical & DCF Engine (Python)
        │  IEC 61400-12 Wind · NREL PVWatts Solar · Arrhenius E-Bus
        │  Explicit DCF Valuation · Monte Carlo VaR · Insurance & DeFi Spillover
        ▼  output/oracle_stress_report.json
Stake-Secured Multi-Oracle Hub (contracts/MultiOracleHub.sol)
        │  2-of-3 Consensus · 500 bps Tolerance · 24h Freshness Guard
        │  ETH Staking · Automatic 25% Byzantine Slashing · Reputation Weighting
        ▼
Automated Yield Pool & 3-Zone DAO Governance (contracts/TokenizedRWAPool.sol)
        │  Tier 3 Stress -> 35% Investor Dividend / 65% Emergency Reserve
        │  Zone 1 (No Override) · Zone 2 (12h Timelock Repair Spend) · Zone 3 (Pause)
```

---

## Repository Structure

```text
MSBD5017_GreenRWA/
├── engine/
│   ├── data_loader.py          # NASA POWER API fetcher & multi-hazard baseline generator
│   ├── physical_models.py      # Transparent Wind, Solar, and Electric Bus physics models
│   ├── dcf_valuation.py        # Explicit DCF valuation, repair shocks & Risk Tier engine
│   ├── run_simulation.py       # Core Texas Freeze pipeline -> oracle_stress_report.json
│   └── final_analytics.py      # Multi-hazard, Monte Carlo VaR, insurance & DeFi spillover
├── data/
│   ├── texas_feb2021_hourly.csv     # Real NASA POWER data: 2021 Texas Winter Storm Uri
│   ├── houston_aug2017_hourly.csv   # Real NASA POWER data: 2017 Houston Hurricane Harvey
│   └── phoenix_jul2023_hourly.csv   # Real NASA POWER data: 2023 Phoenix Extreme Heatwave
├── output/
│   ├── oracle_stress_report.json    # Solidity-ready oracle payload
│   ├── final_analytics_report.json  # Multi-hazard, VaR, insurance & DeFi results
│   ├── stress_test_analysis.png     # Texas Freeze 3-panel engineering & CF figure
│   ├── chart_multihazard_risk.png   # Multi-hazard error bounds & reserve drawdown chart
│   └── chart_insurance_defi.png     # Parametric insurance & DeFi LTV spillover chart
├── contracts/
│   ├── MultiOracleHub.sol      # Multi-node consensus, staking, 25% slashing & reputation
│   └── TokenizedRWAPool.sol    # Automated 35/65 yield split & 3-Zone 12h timelock DAO
├── scripts/
│   └── deploy.ts               # Local Hardhat deployment script
├── test/
│   └── MultiOracleRWAPool.ts   # 7 Hardhat security, slashing & governance unit tests
├── hardhat.config.ts
├── package.json
├── tsconfig.json
├── requirements.txt
└── README.md
```

---

## Prerequisites

* **Python 3.10+** (`numpy`, `pandas`, `matplotlib`)
* **Node.js 18+** & **npm** (for Hardhat 3 & Solidity `0.8.34`)

---

## 1. Setup

### Python Environment
```bash
pip install -r requirements.txt
```

### Smart Contract Dependencies
```bash
npm install
```

---

## 2. Run Off-Chain Climate & Financial Simulations

### A. Core Texas Winter Storm Pipeline
Generates `output/oracle_stress_report.json` and `output/stress_test_analysis.png` using cached real NASA POWER hourly data (automatically queries NASA POWER API if cache is absent):
```bash
cd engine
python3 run_simulation.py
```

### B. Multi-Hazard, Error Bounds, Insurance & DeFi Spillover Analytics
Runs all three historical U.S. disasters (Texas Freeze, Houston Hurricane Harvey, Phoenix Heatwave), 500-trial Monte Carlo 95% confidence bounds, Climate VaR, parametric insurance comparison, and DeFi borrower LTV spillover, saving `output/final_analytics_report.json` and charts:
```bash
cd engine
python3 final_analytics.py
```

---

## 3. Compile, Deploy & Test Smart Contracts

### Compile Solidity Contracts
```bash
npx hardhat compile
```

### Deploy Locally (Hardhat Network)
```bash
npx hardhat run scripts/deploy.ts
```

### Run All 7 Automated Security & Governance Tests
```bash
npx hardhat test
```

**Expected Test Output (`7 passing`):**
1. **Happy Path Consensus:** 2-of-3 consistent reports (`35.0%`, `35.2%`) aggregate to `35.10%` payout (`3.51 ETH`) and `6.49 ETH` emergency reserve.
2. **Byzantine Conflict Rejection:** Diverging reports (`35%` Tier 3 vs. `95%` Tier 1) emit `ConsensusDisputed` and revert payout.
3. **24h Staleness Guard:** Advancing time by `25h` triggers `OracleStale` and blocks stale payouts.
4. **Access Control:** Unauthorized callers revert with `UnauthorizedOracle`.
5. **Anti-Replay Integrity:** Duplicate round submissions revert with `AlreadySubmitted`.
6. **Staking, 25% Slashing & Reputation Weighting:** Unstaked reporting reverts (`InsufficientStake`); Byzantine outlier loses `25%` ETH stake (`OracleSlashed`) and reputation (`100 -> 60`); honest consensus uses reputation-weighted aggregation (`3550 bps`).
7. **3-Zone Bounded DAO Governance:** Reserve spending is blocked on-chain in Zone 1 (`HumanInterventionNotPermitted`), blocked before the 12-hour timelock in Zone 2 (`TimelockNotElapsed`), and executes after `12h` (`ReserveSpendExecuted`).

---

## Key Verified Results Summary

| Metric / Scenario | Verified Output |
| :--- | :--- |
| **Texas Winter Storm Uri (Feb 2021)** | Wind `-43.9%`, Solar `-37.3%`, E-Bus `-23.2%` → **CF Loss `93.6%`** (Tier 3: `35%` Yield / `65%` Reserve) |
| **Houston Hurricane Harvey (Aug 2017)** | Wind `-47.7%`, Solar `-18.5%`, E-Bus `-13.0%` → **CF Loss `77.3%`** (Tier 3) |
| **Phoenix Extreme Heatwave (Jul 2023)** | Wind `-12.1%`, Solar `-14.7%`, E-Bus `-22.7%` → **CF Loss `46.8%`** (Tier 3) |
| **Calibration & Error Bounds (500 runs)** | Wind loss `43.9%` aligns with ERCOT official range (`40–48%`); 95% CI = **`93.6% ± 11.8%`** |
| **Investor Risk Metrics** | Climate VaR: **`$462k` (95%) / `$485k` (99%)**; Reserve survival: **`+$18.6k`** vs. **`-$168.2k`** default |
| **Parametric Insurance Comparison** | Mid-crisis reserve: Insurance Only **`-$204k`** vs. On-Chain Haircut **`+$122k`** vs. Hybrid **`+$259k`** |
| **DeFi Collateral Spillover (70% Init LTV)** | Unprotected default → **`92.6%` LTV (Liquidated > `82%`)** vs. 35% Haircut → **`74.9%` LTV (Safe)** |
