# Combined CL v4.3 + Metals + Agriculture targets: 2026-11-20

- Combined AUM: $22,000.00
- Total child turnover: 7.95% ($1,748.09)
- Stock child turnover (40% cap applies): 4.76%
- Hedge child turnover (uncapped): 3.19%
- Orders: 14
- Source rule: sum strategy-level rounded_trade_shares; never re-round continuous notionals.
- Execute stocks first; review aggregate hedge children after confirmed stock fills.

## Strategy changes and allocation notes

- SCO-vol miners rule sync from target2026-11-18: ATR14 below current-inclusive504/min252 q80, ATR diff20 positive, and m0_ret rolling10/min5 sum < -M0_ret_std_20 (no annualization or sqrt10). BHP/RIO/VALE/SCCO40/30/0/30; executed fixed hold2 overrides notebook config hold3. Sleeve allocation remains12.5% after Metals risk reduction; legacy SPY/XME unchanged. See docs/metals_sco_vol_sync_2026-11-18.md.
- Metals operator risk reduction from target2026-11-17: gap7.5/accel10/SCO-vol12.5/copper7.5/miners12.5%; all other sleeves0. Each Nov16 sleeve allocation halved before the unchanged12% name cap; nominal50%, released50% stays cash, no normalization or automatic restoration. AUM5000, signal rules, legacy DAILY SPY+XME hedges and execution controls unchanged. Recompute hedges from reduced stock targets and distinguish allocation migration from signal turnover. See docs/metals_risk_reduction_2026-11-17.md.
- CL operator risk reduction effective target session 2026-10-23: chemical allocation reduced from 28% to 14%; psx_ref allocation reduced from 5% to 0% (suspended). At that decision, released 19 percentage points remained cash; no renormalization. Later dated decisions below supersede allocation details.
- At that decision other sleeves were unchanged. CL AUM $15,000 and legacy daily beta remain unchanged. CRO retains its own PSX leg and SPY-only hedge: clearing psx_ref does NOT mean flattening all account PSX. Recompute net stocks and component hedges.
- Chemical is halved BEFORE the existing 5% net single-name cap; previously capped names need not fall by exactly half. Allocation migration turnover is not a signal change.
- Chemical decision rationale: operator questioned the economic clarity of asymmetric exits plus renewing hold-21 and potential historical overfitting, not only recent losses. Rules are deterministic and unchanged; overfitting is a concern, not an established finding. Review parameter robustness, simpler exits, hedge/cost attribution and a 28% counterfactual before any restoration. See docs/cl_risk_reduction_2026-10-23.md.
- Agriculture v4.3 joined the main account effective 2026-10-02: $2,000 allocated AUM. Idle allocation remains cash and still counts in account AUM.
- Agriculture uses component-specific hedges: narrow-sector residual sleeves use SPY + MOO for ADM/BG; adm_bg/adm_tsn/bg_tsn use SPY only. Keep its virtual book separate.
- Agriculture stock target state for this package: active. This is not a permanent suspension.
- Agriculture notebook basket weights: crush_vol ADM60/BG40; crush_vol2 ADM70/BG30; crush_vol3 ADM100; adm_tsn equal/opposite ADM/TSN. Each sleeve allocation25%, no extra normalization.
- ADM/TSN rule and allocation sync from 2026-11-16: crush_02 momentum with ADM-minus-TSN adjusted-price distance entry gates; equal/opposite dollar legs, no rolling pair-beta sizing. Operator allocation25% (previously15%); crush_vol25/crush_vol2 25%/ADM-only crush_vol3 25%, adm_bg/adm_bg2/bg_tsn0. Nominal100%, no normalization; AUM2000 unchanged. crush_vol3 uses adjusted_zs volatility with MA50 entry constraints and SPY + MOO explicit hedges. See docs/agri_crush_vol3_sync_2026-11-16.md.
- CURRENT FINAL CL from 2026-11-09: operator chemical20->15%, services20->10%, shipping STAYS10% (initial20% package superseded before execution); refiner3/slow8/bwt2/CRO20/re_c03 10% unchanged. Nominal budget78%, no normalization. AUM and legacy DAILY beta unchanged.
- Rules unchanged: chemical hold2 and L/PP exits; slow HO m1 gate carry_data_2; CRO half-balance SPY-only, re_c03 SPY+XLE. Track allocation migration separately from signal changes. See docs/cl_reweight_2026-11-09.md.
- Existing live suspensions remain: CL fuel and metals; standalone Metals sco_specialty_alloys. Released weights stay in cash.
- Execute only the combined account orders, not standalone strategy order files. Hedge netting uses post-stock executable ETF targets when available, not stale continuous rounded ETF targets.
- Target generation is not evidence of OOS validity or guaranteed live performance; review borrow, earnings/corporate events and confirmed fills.

## Combined account targets

`remaining_to_target = target_shares - post_trade_shares`; non-zero stock values are deferred by strategy-level rounding or the stock-only daily turnover limit.

| instrument_type | instrument | target_shares | target_weight_pct | current_shares | tonight_trade_shares | post_trade_shares | remaining_to_target | previous_close |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| hedge | MOO | 6 | 2.17% | 3 | 3 | 6 | 0 | 79.56 |
| hedge | SPY | 2 | 6.51% | 2 | 0 | 2 | 0 | 715.87 |
| hedge | XLE | 41 | 11.35% | 43 | -2 | 41 | 0 | 60.89 |
| hedge | XME | -6 | -2.33% | -10 | 4 | -6 | 0 | 85.38 |
| stock | ADM | -4 | -1.22% | -4 | 0 | -4 | 0 | 67.13 |
| stock | BG | -2 | -0.83% | 0 | -2 | -2 | 0 | 91.75 |
| stock | BHP | 2 | 0.62% | 4 | -2 | 2 | 0 | 68.55 |
| stock | CE | -14 | -3.02% | -13 | -1 | -14 | 0 | 47.40 |
| stock | DINO | 3 | 1.22% | 3 | 0 | 3 | 0 | 89.72 |
| stock | DK | 10 | 2.74% | 9 | 1 | 10 | 0 | 60.25 |
| stock | DOW | -22 | -3.02% | -21 | -1 | -22 | 0 | 30.25 |
| stock | ERO | 10 | 1.06% | 8 | 2 | 10 | 0 | 23.35 |
| stock | FSUGY | 8 | 0.63% | 16 | -8 | 8 | 0 | 17.45 |
| stock | FTI | -10 | -2.79% | -9 | -1 | -10 | 0 | 61.30 |
| stock | HAL | -9 | -1.30% | -9 | 0 | -9 | 0 | 31.73 |
| stock | LYB | -12 | -3.17% | -11 | 0 | -11 | -1 | 58.19 |
| stock | MPC | -2 | -3.34% | -2 | 0 | -2 | 0 | 367.93 |
| stock | PBF | 3 | 0.84% | 3 | 0 | 3 | 0 | 61.58 |
| stock | PSX | -1 | -1.10% | -1 | 0 | -1 | 0 | 242.71 |
| stock | RIO | 1 | 0.34% | 3 | -2 | 1 | 0 | 74.70 |
| stock | SCCO | 0 | 0.00% | 1 | -1 | 0 | 0 | 141.46 |
| stock | SLB | -13 | -2.83% | -12 | 0 | -12 | -1 | 47.90 |
| stock | TECK | 1 | 0.23% | 1 | 0 | 1 | 0 | 51.58 |
| stock | VALE | 5 | 0.22% | 10 | -5 | 5 | 0 | 9.83 |
| stock | VLO | -2 | -3.08% | -2 | 0 | -2 | 0 | 338.46 |
| stock | WLK | -4 | -1.08% | -4 | 0 | -4 | 0 | 59.23 |

## Net broker orders

| instrument | execution_action | rounded_trade_shares | current_shares | post_child_shares | patient_limit | chase_reference | execution_sequence |
| --- | --- | --- | --- | --- | --- | --- | --- |
| BG | SELL | -2.0 | 0.0 | -2.0 | 91.98 | 91.52 | 1 |
| BHP | SELL | -2.0 | 4.0 | 2.0 | 68.72 | 68.38 | 1 |
| CE | SELL | -1.0 | -13.0 | -14.0 | 47.52 | 47.28 | 1 |
| DK | BUY | 1.0 | 9.0 | 10.0 | 60.1 | 60.4 | 1 |
| DOW | SELL | -1.0 | -21.0 | -22.0 | 30.33 | 30.17 | 1 |
| ERO | BUY | 2.0 | 8.0 | 10.0 | 23.29 | 23.41 | 1 |
| FSUGY | SELL | -8.0 | 16.0 | 8.0 | 17.49 | 17.41 | 1 |
| FTI | SELL | -1.0 | -9.0 | -10.0 | 61.45 | 61.15 | 1 |
| RIO | SELL | -2.0 | 3.0 | 1.0 | 74.89 | 74.51 | 1 |
| SCCO | SELL | -1.0 | 1.0 | 0.0 | 141.81 | 141.11 | 1 |
| VALE | SELL | -5.0 | 10.0 | 5.0 | 9.85 | 9.81 | 1 |
| MOO | BUY | 3.0 | 3.0 | 6.0 | 79.36 | 79.76 | 2 |
| XLE | SELL | -2.0 | 43.0 | 41.0 | 61.04 | 60.74 | 2 |
| XME | BUY | 4.0 | -10.0 | -6.0 | 85.17 | 85.59 | 2 |

## Beta method for 2026-11-20 — as-of 2026-11-19

Continues the operator's 2026-10-09 decision to retain legacy daily beta. Legacy daily-beta method is selected for this session pending further research. Cached-beta targets are comparison-only, not broker instructions. Both methods used identical as-of inventories; stock targets and orders matched. Previous production files were backed up before publication. Cached comparison: /var/folders/g9/s0dqxvt557l2gr1n1d9z_r7m0000gn/T/comm-ls-beta-2026-11-20-u0a0r6k7/cached/targets/2026-11-20. Agriculture's existing component-specific cached beta is unchanged.

## Approved allocation changes — effective 2026-10-12

Metals AUM remains $5,000: gap 15%, accel 20%, SCO-vol 25%, copper 10%, miners 25%; alloys remains suspended with 5% cash. Crypto separate-account AUM is $4,000 (+33.33% vs $3,000), review on 2026-11-12 with no automatic increase or rollback. CL $15,000 and Agriculture $2,000 are unchanged; main AUM remains $22,000. Legacy daily beta remains the live method; allocation migration turnover is not a signal change. Use confirmed fills for ETF orders and attribution. See docs/live_allocation_change_2026-10-12.md.
