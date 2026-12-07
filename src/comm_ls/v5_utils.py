from pathlib import Path

import numpy as np
import pandas as pd

import warnings

__all__ = [
    "load_fut_continuous_data",
    "load_stock_data",
    "calc_pos_with_future",
    "calc_pnl",
    "calc_stats",
    "rolling_betas",
    "save_sim_results",
]

_REPO_ROOT = Path(__file__).resolve().parents[2]


def load_fut_continuous_data(
    ticker: str, *, family: str, root: Path | str | None = None
) -> pd.DataFrame:
    """Load chained futures by source date; preserve arrival for later alignment."""
    if family not in ("", "_2"):
        raise ValueError("family must be '' or '_2'")

    symbol = ticker.strip().upper()
    if not symbol or not symbol.isascii() or not symbol.isalnum():
        raise ValueError(f"Invalid futures symbol: {ticker!r}")

    base = _REPO_ROOT if root is None else Path(root)
    path = base / "data" / "comm" / f"carry_data{family}" / f"{symbol}.csv"
    frame = pd.read_csv(path, low_memory=False)

    dates = pd.to_datetime(frame.pop("date"), errors="raise").dt.normalize()
    if dates.isna().any() or dates.duplicated().any():
        raise ValueError(f"Missing or duplicate source dates: {path}")

    if "arrival" in frame:
        frame["arrival"] = pd.to_datetime(frame["arrival"], errors="raise")

    return frame.set_index(dates.rename("date")).sort_index()


def load_stock_data(
    ticker: str,
    *,
    source: Path | str,
    columns: list[str] | None = None,
    root: Path | str | None = None,
) -> pd.DataFrame:
    """Load one ticker from a processed equity panel or feature-return cache."""
    symbol = ticker.strip().upper()
    path = Path(source)
    if not path.is_absolute():
        path = (_REPO_ROOT if root is None else Path(root)) / path

    keep = None if columns is None else list(dict.fromkeys(["date", "ticker", *columns]))
    frame = pd.read_parquet(
        path, columns=keep, filters=[("ticker", "=", symbol)]
    )
    if frame.empty:
        raise KeyError(f"{symbol} not found in {path}")

    dates = pd.to_datetime(frame.pop("date"), errors="raise").dt.normalize()
    if dates.isna().any() or dates.duplicated().any():
        raise ValueError(f"Missing or duplicate dates for {symbol}: {path}")

    return frame.set_index(dates.rename("date")).sort_index()


def _check_daily_index(index: pd.Index) -> None:
    if (
        not isinstance(index, pd.DatetimeIndex)
        or index.hasnans
        or not index.is_unique
        or not index.is_monotonic_increasing
        or not index.equals(index.normalize())
    ):
        raise ValueError("Expected sorted, unique daily dates in a DatetimeIndex")


def calc_pos_with_future(
    df_sig: pd.DataFrame,
    future_sessions=(),
    *,
    fixed_hold=(),
    hold_days: int = 10,
    delay: int = 1,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return historical post-trade weights and future targets separately."""
    _check_daily_index(df_sig.index)
    if df_sig.empty or not df_sig.columns.is_unique:
        raise ValueError("Expected nonempty signals with unique ticker columns")
    if delay < 0 or hold_days < 1:
        raise ValueError("delay must be >= 0 and hold_days must be >= 1")

    fixed = set(fixed_hold)
    if unknown := fixed.difference(df_sig.columns):
        raise ValueError(f"Unknown fixed-hold tickers: {sorted(unknown)}")

    future = pd.DatetimeIndex(future_sessions, tz=df_sig.index.tz)
    _check_daily_index(future)
    if len(future) and future[0] <= df_sig.index[-1]:
        raise ValueError("All future sessions must follow the signal history")

    sig = df_sig.astype(float)
    if not np.isfinite(sig.to_numpy()).all():
        raise ValueError("Signals must be finite; use 0 only for an intended flat signal")

    # Future dates extend the execution calendar; no new signals are assumed.
    sig = sig.reindex(sig.index.append(future), fill_value=0.0)
    pos = sig.shift(delay, fill_value=0.0)

    for ticker in fixed:
        weights = np.zeros(len(sig))
        active_until = -1
        direction = 0.0
        for i, weight in enumerate(sig[ticker]):
            start = i + delay
            if weight == 0 or start >= len(sig):
                continue

            sign = np.sign(weight)
            if i <= active_until and sign != direction:
                continue  # Preserve v4.3: ignore opposite signals during a hold.

            end = min(start + hold_days, len(sig))
            weights[start:end] = weight
            active_until = end - 1
            direction = sign

        pos[ticker] = weights

    return pos.loc[df_sig.index], pos.loc[future]


def calc_pnl(
    df_pos: pd.DataFrame,
    df_ret: pd.DataFrame,
    slip: float = 25.0,
    *,
    missing: str = 'raise',
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Return per-ticker gross and net daily P&L in portfolio return units."""
    _check_daily_index(df_pos.index)
    _check_daily_index(df_ret.index)
    if not df_pos.columns.is_unique or not df_ret.columns.is_unique:
        raise ValueError("Ticker columns must be unique")
    if not np.isfinite(slip) or slip < 0:
        raise ValueError("slip must be finite and nonnegative")

    pos = df_pos.astype(float)
    if not np.isfinite(pos.to_numpy()).all():
        raise ValueError("Positions must be finite")

    ret = df_ret.reindex(index=pos.index, columns=pos.columns).astype(float)
    previous = pos.shift(1, fill_value=0.0)
    active = previous.ne(0.0)

    if missing not in {"raise", "warn"}:
        raise ValueError("missing must be 'raise' or 'warn'")

    invalid = active & ~np.isfinite(ret)
    if invalid.any().any():
        bad = invalid.stack()
        bad = bad[bad]
        msg = (
            f"Missing/invalid returns on {len(bad)} held ticker-days. "
            f"Examples: {bad.index.tolist()[:5]}"
        )
        if missing == "raise":
            raise ValueError(msg)
        warnings.warn(msg, stacklevel=2)

    gross = (previous * ret.where(active, 0.0)).mask(invalid)
    cost = pos.sub(previous).abs() * slip / 10_000
    return gross, gross - cost


def calc_stats(
    daily_pnl: pd.Series,
    *,
    periods_per_year: int = 252,
    decimals: int | None = 2,
) -> pd.DataFrame:
    """Summarize additive daily P&L; use decimals=None for full precision."""
    _check_daily_index(daily_pnl.index)
    daily = daily_pnl.astype(float)
    if daily.empty or not np.isfinite(daily.to_numpy()).all():
        raise ValueError("Expected nonempty, finite daily portfolio P&L")
    if periods_per_year < 1:
        raise ValueError("periods_per_year must be positive")

    def summarize(x: pd.Series) -> dict:
        annual_ret = x.mean() * periods_per_year
        vol = x.std() * np.sqrt(periods_per_year)
        equity = x.cumsum()
        maxdd = (equity.cummax().clip(lower=0.0) - equity).max()
        return {
            "ret": x.sum(),
            "vol": vol,
            "maxdd": maxdd,
            "calmar": annual_ret / maxdd if maxdd > 0 else np.nan,
            "sharpe": annual_ret / vol if vol > 0 else np.nan,
        }

    rows = {str(year): summarize(x) for year, x in daily.groupby(daily.index.year)}
    rows["Total"] = summarize(daily)
    stats = pd.DataFrame.from_dict(rows, orient="index").rename_axis("Year")
    return stats if decimals is None else stats.round(decimals)


def rolling_betas(
    stock: pd.Series,
    factors: pd.DataFrame,
    *,
    window: int = 252,
    min_obs: int = 126,
    lag: int = 1,
) -> pd.DataFrame:
    """Rolling OLS betas with an intercept, lagged on the stock calendar."""
    _check_daily_index(stock.index)
    if not 2 <= min_obs <= window or lag < 1:
        raise ValueError("Require 2 <= min_obs <= window and lag >= 1")
    if factors.shape[1] not in (1, 2) or not factors.columns.is_unique:
        raise ValueError("Provide one or two distinct factors")
    if not factors.index.is_unique:
        raise ValueError("Factor dates must be unique")

    names = [f"beta_{col}" for col in factors.columns]
    data = (
        pd.concat([stock, factors.reindex(stock.index)], axis=1)
        .astype(float)
        .replace([np.inf, -np.inf], np.nan)
        .dropna()
    )

    y, x = data.iloc[:, 0], data.iloc[:, 1]
    rx = x.rolling(window, min_periods=min_obs)
    vx, xy = rx.var(), rx.cov(y)

    if len(names) == 1:
        out = (xy / vx.where(vx > 0)).to_frame(names[0])
    else:
        z = data.iloc[:, 2]
        rz = z.rolling(window, min_periods=min_obs)
        vz, yz, xz = rz.var(), rz.cov(y), rx.cov(z)
        det = vx * vz - xz**2
        det = det.where((vx > 0) & (vz > 0) & (det > 1e-12 * vx * vz))
        out = pd.DataFrame({
            names[0]: (xy * vz - yz * xz) / det,
            names[1]: (yz * vx - xy * xz) / det,
        })

    out["beta_observations"] = np.minimum(np.arange(1, len(data) + 1), window)
    return out.reindex(stock.index, method="ffill").shift(lag)


def save_sim_results(
    name: str,
    sim_dir: Path | str,
    sig: pd.DataFrame,
    pos: pd.DataFrame,
    pnl: pd.DataFrame,
    net: pd.DataFrame,
    *,
    decimals: int | None = None,
) -> Path:
    """Save per-sleeve backtest CSVs and return the output directory."""
    slug = "-".join(name.strip().lower().split())
    if slug in {"", ".", ".."} or "/" in slug or "\\" in slug:
        raise ValueError("name must be a nonempty sleeve name, not a path")
    if decimals is not None and decimals < 0:
        raise ValueError("decimals must be nonnegative")

    sleeve_dir = Path(sim_dir).expanduser().resolve() / slug
    sleeve_dir.mkdir(parents=True, exist_ok=True)

    float_format = None if decimals is None else f"%.{decimals}f"
    for filename, frame in (
        ("sig.csv", sig),
        ("pos.csv", pos),
        ("pnl.csv", pnl),
        ("net.csv", net),
    ):
        frame.to_csv(sleeve_dir / filename, index=True, float_format=float_format)

    return sleeve_dir