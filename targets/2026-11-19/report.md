# Combined CL v4.3 + Metals + Agriculture targets: 2026-11-19

- Combined AUM: $22,000.00
- Total child turnover: 16.92% ($3,722.93)
- Stock child turnover (40% cap applies): 8.06%
- Hedge child turnover (uncapped): 8.87%
- Orders: 15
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
| hedge | MOO | 6 | 2.21% | 0 | 6 | 6 | 0 | 81.01 |
| hedge | SPY | 2 | 6.64% | 1 | 1 | 2 | 0 | 730.20 |
| hedge | XLE | 41 | 11.42% | 43 | -2 | 41 | 0 | 61.29 |
| hedge | XME | -9 | -3.57% | -16 | 7 | -9 | 0 | 87.37 |
| stock | ADM | -4 | -1.23% | 0 | -4 | -4 | 0 | 67.78 |
| stock | BG | -2 | -0.85% | 0 | -2 | -2 | 0 | 93.19 |
| stock | BHP | 4 | 1.28% | 8 | -4 | 4 | 0 | 70.33 |
| stock | CE | -14 | -3.07% | -13 | -1 | -14 | 0 | 48.21 |
| stock | DINO | 3 | 1.24% | 2 | 1 | 3 | 0 | 90.64 |
| stock | DK | 10 | 2.74% | 9 | 1 | 10 | 0 | 60.32 |
| stock | DOW | -22 | -3.04% | -21 | 0 | -21 | -1 | 30.37 |
| stock | ERO | 9 | 0.98% | 8 | 0 | 8 | 1 | 23.92 |
| stock | FSUGY | 8 | 0.64% | 16 | -8 | 8 | 0 | 17.69 |
| stock | FTI | -10 | -2.84% | -9 | -1 | -10 | 0 | 62.43 |
| stock | HAL | -10 | -1.43% | -9 | 0 | -9 | -1 | 31.44 |
| stock | LYB | -12 | -3.19% | -11 | 0 | -11 | -1 | 58.46 |
| stock | MPC | -2 | -3.40% | -2 | 0 | -2 | 0 | 373.86 |
| stock | PBF | 3 | 0.85% | 3 | 0 | 3 | 0 | 62.39 |
| stock | PSX | -1 | -1.11% | -1 | 0 | -1 | 0 | 244.83 |
| stock | RIO | 3 | 1.04% | 6 | -3 | 3 | 0 | 75.90 |
| stock | SCCO | 1 | 0.66% | 3 | -2 | 1 | 0 | 146.21 |
| stock | SLB | -12 | -2.64% | -12 | 0 | -12 | 0 | 48.41 |
| stock | TECK | 1 | 0.24% | 1 | 0 | 1 | 0 | 52.43 |
| stock | VALE | 10 | 0.46% | 21 | -11 | 10 | 0 | 10.04 |
| stock | VLO | -2 | -3.12% | -2 | 0 | -2 | 0 | 343.70 |
| stock | WLK | -4 | -1.09% | -4 | 0 | -4 | 0 | 59.69 |

## Net broker orders

| instrument | execution_action | rounded_trade_shares | current_shares | post_child_shares | patient_limit | chase_reference | execution_sequence |
| --- | --- | --- | --- | --- | --- | --- | --- |
| ADM | SELL | -4.0 | 0.0 | -4.0 | 67.95 | 67.61 | 1 |
| BG | SELL | -2.0 | 0.0 | -2.0 | 93.42 | 92.96 | 1 |
| BHP | SELL | -4.0 | 8.0 | 4.0 | 70.51 | 70.15 | 1 |
| CE | SELL | -1.0 | -13.0 | -14.0 | 48.33 | 48.09 | 1 |
| DINO | BUY | 1.0 | 2.0 | 3.0 | 90.41 | 90.87 | 1 |
| DK | BUY | 1.0 | 9.0 | 10.0 | 60.17 | 60.47 | 1 |
| FSUGY | SELL | -8.0 | 16.0 | 8.0 | 17.73 | 17.65 | 1 |
| FTI | SELL | -1.0 | -9.0 | -10.0 | 62.59 | 62.27 | 1 |
| RIO | SELL | -3.0 | 6.0 | 3.0 | 76.09 | 75.71 | 1 |
| SCCO | SELL | -2.0 | 3.0 | 1.0 | 146.58 | 145.84 | 1 |
| VALE | SELL | -11.0 | 21.0 | 10.0 | 10.07 | 10.01 | 1 |
| MOO | BUY | 6.0 | 0.0 | 6.0 | 80.81 | 81.21 | 2 |
| SPY | BUY | 1.0 | 1.0 | 2.0 | 728.37 | 732.03 | 2 |
| XLE | SELL | -2.0 | 43.0 | 41.0 | 61.44 | 61.14 | 2 |
| XME | BUY | 7.0 | -16.0 | -9.0 | 87.15 | 87.59 | 2 |

## Beta method for 2026-11-19 — as-of 2026-11-18

Continues the operator's 2026-10-09 decision to retain legacy daily beta. Legacy daily-beta method is selected for this session pending further research. Cached-beta targets are comparison-only, not broker instructions. Both methods used identical as-of inventories; stock targets and orders matched. Previous production files were backed up before publication. Cached comparison: /var/folders/g9/s0dqxvt557l2gr1n1d9z_r7m0000gn/T/comm-ls-beta-2026-11-19-4xnojt7s/cached/targets/2026-11-19. Agriculture's existing component-specific cached beta is unchanged.

## Approved allocation changes — effective 2026-10-12

Metals AUM remains $5,000: gap 15%, accel 20%, SCO-vol 25%, copper 10%, miners 25%; alloys remains suspended with 5% cash. Crypto separate-account AUM is $4,000 (+33.33% vs $3,000), review on 2026-11-12 with no automatic increase or rollback. CL $15,000 and Agriculture $2,000 are unchanged; main AUM remains $22,000. Legacy daily beta remains the live method; allocation migration turnover is not a signal change. Use confirmed fills for ETF orders and attribution. See docs/live_allocation_change_2026-10-12.md.
