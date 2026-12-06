# Combined CL v4.3 + Metals + Agriculture targets: 2026-12-01

- Combined AUM: $22,000.00
- Total child turnover: 1.75% ($384.23)
- Stock child turnover (40% cap applies): 0.53%
- Hedge child turnover (uncapped): 1.21%
- Orders: 4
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
- CL focus weights effective 2026-11-23: chemical15/shipping0/refiner3/re_slow8/psx_ref0/services0/metals0/bwt0/fuel0/CRO20/re_c03 10%. Nominal56%; released allocation remains cash, no renormalization. AUM, signal rules, execution policy, and legacy DAILY beta unchanged.
- This is an allocation focus on chemical/refiner-related sleeves, not activation of the separate research-only REFINERY_CRACK strategy. Recompute hedges and net shared ticker ownership from actual fills; track allocation migration separately.
- CURRENT CL from 2026-11-25: refiner and refiner_slow (re_slow) temporarily paused at 0%. Chemical15/CRO20/re_c03 10% remain, 45% nominal budget, no renormalization or automatic restoration. Net shared stock positions and recompute hedges.
- CURRENT CL from 2026-11-30: add CRP-03 at 5%; CRC stays off. Chemical15/CRO20/re_c03 10% unchanged, 50% nominal budget. CRP uses June crack_03 and CO carry, lagged 252-session pair beta, two-session smoothing and next-session stock targets. SPY-only residual convention; legacy daily ETF beta remains the live method. Review netted whole-share and partial-fill exposures before execution.
- Existing live suspensions remain: CL fuel and metals; standalone Metals sco_specialty_alloys. Released weights stay in cash.
- Execute only the combined account orders, not standalone strategy order files. Hedge netting uses post-stock executable ETF targets when available, not stale continuous rounded ETF targets.
- Target generation is not evidence of OOS validity or guaranteed live performance; review borrow, earnings/corporate events and confirmed fills.

## Combined account targets

`remaining_to_target = target_shares - post_trade_shares`; non-zero stock values are deferred by strategy-level rounding or the stock-only daily turnover limit.

| instrument_type | instrument | target_shares | target_weight_pct | current_shares | tonight_trade_shares | post_trade_shares | remaining_to_target | previous_close |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| hedge | MOO | 5 | 1.83% | 6 | -1 | 5 | 0 | 80.37 |
| hedge | SPY | 1 | 3.33% | 1 | 0 | 1 | 0 | 732.92 |
| hedge | XLE | 57 | 16.12% | 54 | 3 | 57 | 0 | 62.22 |
| hedge | XME | -4 | -1.62% | -4 | 0 | -4 | 0 | 89.05 |
| stock | ADM | -4 | -1.22% | -4 | 0 | -4 | 0 | 67.00 |
| stock | BG | -2 | -0.81% | -2 | 0 | -2 | 0 | 89.43 |
| stock | BHP | 2 | 0.67% | 2 | 0 | 2 | 0 | 73.23 |
| stock | CE | -14 | -3.02% | -15 | 0 | -15 | 1 | 47.45 |
| stock | DINO | -3 | -1.22% | -3 | 0 | -3 | 0 | 89.29 |
| stock | DOW | -23 | -3.13% | -21 | -2 | -23 | 0 | 29.91 |
| stock | FSUGY | 8 | 0.68% | 8 | 0 | 8 | 0 | 18.75 |
| stock | LYB | -12 | -3.13% | -11 | -1 | -12 | 0 | 57.38 |
| stock | MPC | -2 | -3.38% | -2 | 0 | -2 | 0 | 371.64 |
| stock | PBF | -5 | -1.34% | -5 | 0 | -5 | 0 | 59.05 |
| stock | PSX | -1 | -1.12% | -1 | 0 | -1 | 0 | 245.92 |
| stock | RIO | 1 | 0.35% | 1 | 0 | 1 | 0 | 77.29 |
| stock | SCCO | 1 | 0.66% | 1 | 0 | 1 | 0 | 145.75 |
| stock | VALE | 5 | 0.23% | 5 | 0 | 5 | 0 | 10.33 |
| stock | VLO | -2 | -3.09% | -2 | 0 | -2 | 0 | 339.65 |
| stock | WLK | -4 | -1.15% | -4 | 0 | -4 | 0 | 63.06 |

## Net broker orders

| instrument | execution_action | rounded_trade_shares | current_shares | post_child_shares | patient_limit | chase_reference | execution_sequence |
| --- | --- | --- | --- | --- | --- | --- | --- |
| DOW | SELL | -2.0 | -21.0 | -23.0 | 29.98 | 29.84 | 1 |
| LYB | SELL | -1.0 | -11.0 | -12.0 | 57.52 | 57.24 | 1 |
| MOO | SELL | -1.0 | 6.0 | 5.0 | 80.57 | 80.17 | 2 |
| XLE | BUY | 3.0 | 54.0 | 57.0 | 62.06 | 62.38 | 2 |

## Beta method for 2026-12-01 — as-of 2026-11-30

Continues the operator's 2026-10-09 decision to retain legacy daily beta. Legacy daily-beta method is selected for this session pending further research. Cached-beta targets are comparison-only, not broker instructions. Both methods used identical as-of inventories; stock targets and orders matched. Previous production files were backed up before publication. Cached comparison: /var/folders/g9/s0dqxvt557l2gr1n1d9z_r7m0000gn/T/comm-ls-beta-2026-12-01-we9cplln/cached/targets/2026-12-01. Agriculture's existing component-specific cached beta is unchanged.

## Approved allocation changes — effective 2026-10-12

Metals AUM remains $5,000: gap 15%, accel 20%, SCO-vol 25%, copper 10%, miners 25%; alloys remains suspended with 5% cash. Crypto separate-account AUM is $4,000 (+33.33% vs $3,000), review on 2026-11-12 with no automatic increase or rollback. CL $15,000 and Agriculture $2,000 are unchanged; main AUM remains $22,000. Legacy daily beta remains the live method; allocation migration turnover is not a signal change. Use confirmed fills for ETF orders and attribution. See docs/live_allocation_change_2026-10-12.md.
