from pathlib import Path

import pandas as pd

from bisect import bisect_left

from comm_ls.v5_utils import load_fut_continuous_data


__all__ = [
    "calc_hg_cl_ratio",
    "load_refinery_crack_data",
    "load_soybean_crush_data",
]

_REPO_ROOT = Path(__file__).resolve().parents[2]


def calc_hg_cl_ratio(
    crude: str = "CL", *, family: str, root: Path | str | None = None
) -> pd.DataFrame:
    """Build HG / CL, CO, or HO using the v4.3 contract selection rules."""
    crude = crude.strip().upper()
    if crude not in {"CL", "CO", "HO"}:
        raise ValueError("crude must be CL, CO, or HO")
    if family not in {"", "_2"}:
        raise ValueError("family must be '' or '_2'")

    base = _REPO_ROOT if root is None else Path(root)
    comm = base / "data" / "comm"
    raw = comm / "raw_data"
    if not raw.is_dir():
        raw = comm

    def read_contracts(symbol, months):
        out = {}
        for path in sorted((raw / symbol).glob("?????.csv")):
            key = path.stem
            if not key[:4].isdigit() or key[-1] not in months:
                continue
            if not 2010 <= int(key[:4]) <= pd.Timestamp.today().year:
                continue
            frame = pd.read_csv(path, usecols=["date", "px_settle", "volume"])
            frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
            for col in ("px_settle", "volume"):
                frame[col] = pd.to_numeric(frame[col], errors="coerce")
            out[key] = (
                frame.dropna(subset=["date"]).sort_values("date")
                .drop_duplicates("date", keep="last").set_index("date")
            )
        return out

    hg_data = read_contracts("HG", "HKNUZ")
    energy_data = read_contracts(crude, "HMUZ")
    if len(hg_data) < 2 or not energy_data:
        raise ValueError(f"Insufficient HG/{crude} contract history")

    energy_keys = sorted(energy_data)
    volume = pd.DataFrame({k: v["volume"] for k, v in hg_data.items()})
    volume = volume.sort_index(axis=1).rolling(3, min_periods=1).mean()
    hg_keys = list(volume)
    start, tail = volume.index[0], hg_keys[-1]
    hg_parts, energy_parts = [], []

    def append_pair(hg_key, energy_key, end=None):
        for frame, parts in (
            (hg_data[hg_key], hg_parts),
            (energy_data[energy_key], energy_parts),
        ):
            keep = frame.index > start
            if end is not None:
                keep &= frame.index <= end
            parts.append(frame.loc[keep, "px_settle"])

    for current, following in zip(hg_keys, hg_keys[1:]):
        valid = volume.index[volume[current] >= volume[following]]
        if valid.empty:
            continue
        end = valid[-1]
        j = min(bisect_left(energy_keys, current) + 1, len(energy_keys) - 1)
        append_pair(current, energy_keys[j], end)
        start, tail = end, following

    j = min(bisect_left(energy_keys, tail), len(energy_keys) - 1)
    append_pair(tail, energy_keys[j])
    hist = pd.DataFrame({"hg": pd.concat(hg_parts), "cl": pd.concat(energy_parts)})
    hist = hist.sort_index()
    hist = hist.loc[~hist.index.duplicated(keep="last")].copy()
    hist["ratio"] = hist["hg"].ffill() / hist["cl"].ffill()

    hg = load_fut_continuous_data("HG", family=family, root=base)
    energy = load_fut_continuous_data(crude, family=family, root=base)
    pairs = [(f"{m}_con", f"{m}_settle") for m in "HMUZ"]
    if not all(col in energy for pair in pairs for col in pair):
        pairs = [(f"M{i}_con", f"M{i}_settle") for i in range(3)]

    rows = []
    for date in hg.index.intersection(energy.index):
        if date <= hist.index.max():
            continue
        hg_key, hg_px = hg.loc[date, ["M0_con", "M0_settle"]]
        if pd.isna(hg_key) or pd.isna(hg_px):
            continue

        row = energy.loc[date]
        candidates = sorted(
            (str(row[con]), float(row[px]))
            for con, px in pairs
            if pd.notna(row[con]) and pd.notna(row[px])
        )
        if candidates:
            key, price = next(
                (x for x in candidates if x[0] > str(hg_key)), candidates[-1]
            )
            rows.append((date, hg_px, price, hg_px / price, hg_key, key))

    if not rows:
        return hist
    live = pd.DataFrame(
        rows, columns=["date", "hg", "cl", "ratio", "hg_contract", "cl_contract"]
    ).set_index("date")
    return pd.concat([hist, live]).sort_index()


def _read_crack_frame(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path) if path.suffix.lower() == ".csv" else pd.read_parquet(path)

    df["date"] = pd.to_datetime(df["date"], errors="raise").dt.normalize()
    if df["date"].isna().any() or df["date"].duplicated().any():
        raise ValueError(f"Missing or duplicate crack dates: {path}")

    for col in ("arrival", "quarterly_arrival", "quarterly_source_arrival"):
        if col in df:
            df[col] = pd.to_datetime(df[col], errors="raise")

    return df.set_index("date").sort_index()


def load_refinery_crack_data(
    *,
    root: Path | str | None = None,
    start=None,
    end=None,
    include_quarterly: bool = False,
    quarterly_path: Path | str | None = None,
) -> pd.DataFrame:
    """Load June crack variants and optionally join a quarterly snapshot."""
    if include_quarterly and quarterly_path is not None:
        raise ValueError("Use include_quarterly or quarterly_path, not both")

    base = _REPO_ROOT if root is None else Path(root)
    folder = base / "data" / "processed"
    june = _read_crack_frame(folder / "refinery_crack_signals.parquet")

    required = {"arrival", "crack_01", "crack_02", "crack_03"}
    if missing := required.difference(june.columns):
        raise ValueError(f"Missing June crack columns: {sorted(missing)}")

    if include_quarterly or quarterly_path is not None:
        if include_quarterly:
            path = folder / "refinery_crack_quarterly.parquet"
        else:
            path = Path(quarterly_path)
            if not path.is_absolute():
                path = base / path

        quarter = _read_crack_frame(path)
        if include_quarterly and quarter.index.max() != june.index.max():
            raise ValueError("Quarterly/June date mismatch; refresh the crack cache")

        if overlap := june.columns.intersection(quarter.columns).tolist():
            raise ValueError(f"Quarterly columns overlap June columns: {overlap}")

        june = june.join(quarter, how="left")

    return june.loc[start:end]


from comm_ls.commodity import _load_contract_market_data
from comm_ls.soybean_complex import build_seasonality_adjusted_soybean_crush

# 复用 v5_lib 里已有的 Path、pd、_REPO_ROOT、load_fut_continuous_data。
_SOY_MONTHS = {"zm": "FHKNQUVZ", "zl": "FHKNQUVZ", "zs": "FHKNQUXX"}

# 每组第二项：前几个换月截止日属于合约年份的上一年。
_SOY_ROLLS = {
    "crush_01": (("12-10", "02-10", "04-10", "06-10",
                  "07-10", "08-10", "09-10", "10-10"), 1),
    "crush_02": (("10-10", "12-10", "02-10", "04-10",
                  "05-10", "06-10", "07-10", "08-10"), 2),
    "crush_03": (("07-10", "09-10", "11-10", "01-10",
                  "02-10", "03-10", "04-10", "05-10"), 3),
}


def _soy_calendar_crush(contracts, years, rolls, prior_year_slots):
    pieces, previous_end = [], None
    for year in years:
        for i, month_day in enumerate(rolls):
            ids = {leg: f"{year}{months[i]}" for leg, months in _SOY_MONTHS.items()}
            if any(key not in contracts[leg] for leg, key in ids.items()):
                continue

            prices = pd.concat(
                {leg: contracts[leg][key] for leg, key in ids.items()},
                axis=1,
                sort=True,
            )
            end = pd.Timestamp(f"{year - (i < prior_year_slots)}-{month_day}")
            if previous_end is None:
                piece = prices.loc[prices.index < end]
            else:
                piece = prices.loc[(prices.index > previous_end) & (prices.index <= end)]
            previous_end = end

            if not piece.empty:
                pieces.append(piece.assign(**{f"contract_{k}": v for k, v in ids.items()}))

    if not pieces:
        raise ValueError("No soybean crush calendar segments found")

    out = pd.concat(pieces, verify_integrity=True).sort_index()
    # Convert ZM ($/short ton), ZL (cents/lb), ZS (cents/bu) to $/bu.
    return out.assign(crush=0.022 * out.zm + 0.11 * out.zl - 0.01 * out.zs)


def load_soybean_crush_data(
    *, family: str = "_2", root: Path | str | None = None, start=None, end=None
) -> pd.DataFrame:
    """Load matched, fixed-calendar and seasonally adjusted soybean crush."""
    if family not in {"", "_2"}:
        raise ValueError("family must be '' or '_2'")

    base = _REPO_ROOT if root is None else Path(root)
    comm = base / "data" / "comm"
    path = base / "data" / "processed" / f"soybean_complex_signals{family}.parquet"
    matched = "matched_soybean_crush_spread"
    fields = ["matched_soybean_crush_contract", matched]
    fields += [f"{matched}_chg_{n}d" for n in (5, 10, 21, 30, 42, 63)]

    signals = pd.read_parquet(
        path,
        columns=["symbol", "date", "arrival", *fields],
        filters=[("symbol", "in", ["ZS", "ZM", "ZL"])],
    )
    if signals.empty:
        raise ValueError(f"No soybean rows in {path}")

    signals["date"] = pd.to_datetime(signals["date"], errors="raise").dt.normalize()
    signals["arrival"] = pd.to_datetime(signals["arrival"], errors="raise")
    by_date = signals.groupby("date")
    if by_date[fields].nunique().gt(1).any().any():
        raise ValueError("Conflicting matched crush data on the same date")
    out = by_date[fields].first()
    out["arrival"] = by_date["arrival"].max()

    contracts = {}
    for leg in _SOY_MONTHS:
        market = _load_contract_market_data(comm / leg.upper())
        contracts[leg] = {
            key: pd.to_numeric(
                rows.sort_values("date").drop_duplicates("date", keep="last")
                .set_index("date")["settle"],
                errors="coerce",
            )
            for key, rows in market.groupby("contract")
        }

    years = sorted({
        int(key[:4]) for key in contracts["zm"]
        if len(key) == 5 and key[:4].isdigit() and int(key[:4]) >= 2010
    })
    for name, (rolls, prior_year_slots) in _SOY_ROLLS.items():
        variant = _soy_calendar_crush(contracts, years, rolls, prior_year_slots)
        out[name] = variant["crush"]
        for leg in _SOY_MONTHS:
            out[f"{name}_contract_{leg}"] = variant[f"contract_{leg}"]
        for n in (5, 10, 21, 30, 42, 50, 60, 90):
            out[f"{name}_chg_{n}d"] = variant["crush"].diff(n)

    out = out.join(build_seasonality_adjusted_soybean_crush(comm, out.index))
    out["zs"] = load_fut_continuous_data("ZS", family=family, root=base)["M0_settle"]
    zs = out["zs"].mask(out["zs"].eq(0))
    for col in ("raw", "median", "adjusted"):
        out[f"{col}_zs"] = out[col].div(zs) * 1_000

    return out.sort_index().loc[start:end]