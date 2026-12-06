"""CL v4.3 notebook CRP-03 stock targets (before portfolio netting)."""
import numpy as np
import pandas as pd

from comm_ls.cl_v32_strategy import SleeveConfig
from comm_ls.etf_research import (
    load_fut_continuous_data,
    load_refinery_crack_data,
    rolling_betas,
)

REFINERS = {'VLO': .6, 'PSX': .2, 'MPC': .2}
PRODUCERS = {'EOG': .6, 'FANG': .2, 'COP': .2}
CRP_CONFIG = SleeveConfig(
    weight=.05, tickers=tuple(REFINERS) + tuple(PRODUCERS),
    feature_symbol='CRP', feature='crp_state', threshold=1., side_mult=1,
    position_mode='sign', hold_days=None, rolling_days=None, sector_hedge=None,
    internal_weights={k: .5 * v for k, v in (REFINERS | PRODUCERS).items()},
    signal_rule='crp_precomputed',
)


def crp_signal(crack, brent, calendar):
    level = crack.reindex(calendar).ffill()
    vol = crack.rolling(30, min_periods=20).std().reindex(calendar).ffill()
    carry = brent.carry.reindex(calendar)
    d10, d20 = carry.diff(10), carry.diff(20)
    sd = carry.rolling(20, min_periods=10).std()
    brent_rolling = brent.m0_ret.rolling(30, min_periods=20)
    momentum = brent_rolling.sum().reindex(calendar)
    shock = brent_rolling.std().reindex(calendar)
    long = pd.Series(np.nan, index=calendar)
    short = long.copy()
    long.loc[(level.diff(20) > vol) & (d20 > 2 * sd)] = 1.
    long.loc[(level.diff(5) < -vol / 2) | (d10 < -1.5 * sd)] = 0.
    short.loc[(level.diff(30) < -vol) & (d20 < -sd) & (momentum > shock)] = -1.
    short.loc[(level.diff(5) > vol / 2) | (d10 > sd)] = 0.
    return long.ffill().fillna(0) + short.ffill().fillna(0)


def load_crp_features(root, cache_dir, suffix):
    crack = load_refinery_crack_data(root=root)
    brent = load_fut_continuous_data('CO', root=root, family='_2')
    cache = pd.read_parquet(cache_dir / f'CL-multi_return{suffix}.parquet',
                            columns=['date', 'ticker', 'raw_return', 'feature_alignment_mode'])
    cache = cache.loc[cache.ticker.isin(CRP_CONFIG.tickers)].copy()
    if set(cache.feature_alignment_mode.dropna()) != {'stock_observation_asof'}:
        raise ValueError('CRP requires the CL stock-observation cache')
    cache.date = pd.to_datetime(cache.date).dt.normalize()
    raw, states = {}, {}
    for ticker in CRP_CONFIG.tickers:
        frame = cache.loc[cache.ticker.eq(ticker)].set_index('date').sort_index()
        if frame.empty or frame.index.has_duplicates:
            raise ValueError(f'Missing or duplicate CRP calendar: {ticker}')
        raw[ticker] = frame.raw_return
        states[ticker] = crp_signal(crack.crack_03, brent, frame.index)
    raw, states = pd.DataFrame(raw).sort_index(), pd.DataFrame(states).sort_index()
    # Match notebook basket construction; separately require complete current
    # observations for live use instead of treating missing live returns as zero.
    def basket(weights):
        return raw[list(weights)].mul(pd.Series(weights) * .5).fillna(0).sum(axis=1)

    beta = rolling_betas(basket(REFINERS), basket(PRODUCERS).to_frame('short'),
                         window=252, min_obs=126, lag=1).beta_short
    unit = pd.concat([states[list(REFINERS)].mul(pd.Series(REFINERS) * .5),
                      states[list(PRODUCERS)].mul(pd.Series(PRODUCERS) * -.5)
                      .mul(beta, axis=0)], axis=1).loc['2012-01-01':]
    out = unit.rolling(2, min_periods=1).mean().add_prefix('crp_weight_')
    out['crp_state'] = states['VLO']
    out['__feature_observed__crp_state'] = True
    out['crp_pair_beta'] = beta
    out['crp_inputs_valid'] = (
        raw.notna().all(axis=1) & raw.abs().lt(np.inf).all(axis=1)
        & beta.map(np.isfinite)
        & crack.crack_03.reindex(raw.index).map(np.isfinite)
        & brent[['carry', 'm0_ret']].reindex(raw.index).apply(np.isfinite).all(axis=1)
    )
    out['crp_crack_arrival'] = crack.arrival
    out['crp_brent_arrival'] = pd.to_datetime(brent.arrival)
    return out


def validate_crp_target(features, as_of, target_date):
    """Use the notebook's as-of smoothed vector for the next US session."""
    known = features.loc[:as_of]
    recent = known.loc[known['__feature_observed__crp_state'].eq(True)].tail(2)
    if len(recent) != 2 or recent.index[-1] != as_of or not recent.crp_inputs_valid.eq(True).all():
        raise ValueError(f'Missing CRP inputs for the last two US observations through {as_of.date()}')
    opening = target_date.replace(hour=9, minute=30).tz_localize('America/New_York')
    for name in ('crp_crack_arrival', 'crp_brent_arrival'):
        arrival = pd.to_datetime(recent[name]).dt.tz_localize('Asia/Hong_Kong')
        if arrival.isna().any() or arrival.gt(opening).any():
            raise ValueError(f'Missing or late CRP arrival: {name}')
    weights = recent.iloc[-1][[f'crp_weight_{t}' for t in CRP_CONFIG.tickers]].astype(float)
    weights.index = CRP_CONFIG.tickers
    if not np.isfinite(weights).all():
        raise ValueError('Nonfinite CRP target')
    return weights, recent.iloc[-1].crp_pair_beta
