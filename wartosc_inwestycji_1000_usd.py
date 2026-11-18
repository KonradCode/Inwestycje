from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.ticker import StrMethodFormatter

BASE_DIR = Path(__file__).resolve().parent
INITIAL_USD = 1000.0


def load_monthly_close(filename: str, name: str) -> pd.Series:
    df = pd.read_csv(BASE_DIR / filename, comment="#", parse_dates=["Data"])
    values = pd.to_numeric(df.set_index("Data")["Zamkniecie"], errors="coerce").dropna()
    values = values[~values.index.duplicated(keep="last")].sort_index()
    values.index = values.index.to_period("M").to_timestamp("M")
    return values.rename(name)


# Monthly exchange rates: PLN for one EUR/USD.
fx = pd.read_csv(BASE_DIR / "fx_m.csv", comment="#", parse_dates=["Data"])
fx = fx.set_index("Data").sort_index()
fx = fx[["EUR", "USD"]].apply(pd.to_numeric, errors="coerce")
fx.index = fx.index.to_period("M").to_timestamp("M")
fx = fx.groupby(level=0).last().dropna()

prices = pd.concat(
    [
        load_monthly_close("11b_m.csv", "11 bit studios"),
        load_monthly_close("orcl_us_m.csv", "Oracle"),
        load_monthly_close("msft_us_m.csv", "Microsoft"),
    ],
    axis=1,
).sort_index()
data = prices.join(fx, how="inner").dropna()
if data.empty:
    raise ValueError("Brak wspólnego zakresu dat dla plików z cenami i kursami.")

# Each holding starts with the same USD value. US shares are valued in USD;
# the Polish-listed stock is converted from PLN back to USD at each month end.
values = pd.DataFrame(index=data.index)
values["11 bit studios"] = INITIAL_USD * (data["11 bit studios"] / data["11 bit studios"].iloc[0]) * (data["USD"] .iloc[0] / data["USD"])
values["Oracle"] = INITIAL_USD * data["Oracle"] / data["Oracle"].iloc[0]
values["Microsoft"] = INITIAL_USD * data["Microsoft"] / data["Microsoft"].iloc[0]

# Polish-listed ETF: convert the USD investment to PLN at purchase,
# then value it back in USD using each month's USD/PLN rate.
etf_bcash = load_monthly_close("etfbcash_pl_m.csv", "ETF B-Cash (PLN, bez wypłat)")
etf_data = pd.concat([etf_bcash, fx["USD"].rename("USD/PLN")], axis=1).dropna()
etf_data = etf_data.loc[etf_data.index <= data.index[-1]]
if not etf_data.empty:
    values["ETF B-Cash (PLN, bez wypłat)"] = (
        INITIAL_USD
        * (etf_data["ETF B-Cash (PLN, bez wypłat)"] / etf_data["ETF B-Cash (PLN, bez wypłat)"].iloc[0])
        * (etf_data["USD/PLN"].iloc[0] / etf_data["USD/PLN"])
    )

# Currency investment: use $1,000 to buy EUR at the initial EUR/USD cross-rate,
# then value the EUR holding in USD at each month end.
eur_usd = data["USD"] / data["EUR"]
values["EUR (waluta)"] = INITIAL_USD * eur_usd / eur_usd.iloc[0]
values["Gotówka USD"] = INITIAL_USD

# IEF monthly close-price performance, starting at its own first available month.
# Distributions are not included because this file has no adjusted-close data.
ief_close = load_monthly_close("ief_us_m1.csv", "IEF (bez wypłat)")
ief_close = ief_close.loc[:data.index[-1]]
ief_value = (INITIAL_USD * ief_close / ief_close.iloc[0]).rename("IEF (bez wypłat)")
values = values.join(ief_value, how="outer").sort_index()

# Add the requested US stocks, each starting with $1,000 at its first
# available monthly close and ending at the last common data month.
additional_stocks = {
    "googl_us_m.csv": "Alphabet (GOOGL)",
    "meta_us_m.csv": "Meta",
    "nvda_us_m.csv": "NVIDIA",
    "avgo_us_m.csv": "Broadcom",
    "amzn_us_m.csv": "Amazon",
    "aapl_us_m.csv": "Apple",
    "tsm_us_m.csv": "TSMC",
}
last_month = data.index[-1]
for filename, name in additional_stocks.items():
    close = load_monthly_close(filename, name).loc[:last_month]
    if not close.empty:
        values[name] = INITIAL_USD * close / close.iloc[0]

fig, ax = plt.subplots(figsize=(16, 9))
for column in values.columns:
    ax.plot(values.index, values[column], label=column, linewidth=1.8)

ax.axhline(INITIAL_USD, color="black", linewidth=0.8, alpha=0.7)
ax.set_title(f"Wartość inwestycji {INITIAL_USD:,.0f} USD od {values.index[0]:%Y-%m}")
ax.set_xlabel("Data")
ax.set_ylabel("Wartość inwestycji (USD)")
ax.yaxis.set_major_formatter(StrMethodFormatter("${x:,.0f}"))
ax.grid(True, alpha=0.25)
ax.legend(loc="best")
fig.tight_layout()
output = BASE_DIR / "wartosc_inwestycji_1000_usd.png"
fig.savefig(output, dpi=160)

print(f"Zapisano wykres: {output}")
print("Wyniki końcowe posortowane według nominalnej stopy zwrotu:")

# This file provides year-over-year CPI inflation rates (%), not a CPI index.
# Convert each annual rate to an equivalent monthly rate and chain it to get
# an approximate inflation factor over each investment's holding period.
cpi_df = pd.read_csv(BASE_DIR / "cpiyus_m_m.csv", comment="#", parse_dates=["Data"])
cpi = pd.to_numeric(cpi_df.set_index("Data")["Zamkniecie"], errors="coerce").dropna()
cpi.index = cpi.index.to_period("M").to_timestamp("M")
cpi = cpi.groupby(level=0).last()
cpi = cpi[cpi > -100]
monthly_inflation_factor = (1 + cpi / 100) ** (1 / 12)
cpi_index = monthly_inflation_factor.cumprod()
fx_usd_pln = fx["USD"]

results = []
for name in values.columns:
    series = values[name].dropna()
    if series.empty:
        continue
    start_date, end_date = series.index[0], series.index[-1]
    start_usd = INITIAL_USD
    end_usd = float(series.iloc[-1])
    start_rate = float(fx_usd_pln.loc[start_date])
    end_rate = float(fx_usd_pln.loc[end_date])
    start_pln = start_usd * start_rate
    end_pln = end_usd * end_rate

    cpi_at_dates = cpi_index.reindex([start_date, end_date]).ffill()
    inflation_factor = float(cpi_at_dates.iloc[1] / cpi_at_dates.iloc[0])
    real_end_usd = end_usd / inflation_factor
    nominal_return = end_usd / start_usd - 1
    results.append((name, end_usd, nominal_return, start_date, start_pln, end_pln, real_end_usd))

sorted_results = sorted(results, key=lambda row: row[2], reverse=True)
summary = pd.DataFrame(
    [
        {
            "Instrument": name,
            "Data początku": start_date.strftime("%Y-%m"),
            "Wartość początkowa (USD)": INITIAL_USD,
            "Wartość początkowa (PLN)": start_pln,
            "Wartość końcowa (USD)": end_usd,
            "Wartość końcowa (PLN)": end_pln,
            "Wartość końcowa USD po korekcie inflacji": real_end_usd,
            "Stopa zwrotu nominalna (%)": nominal_return * 100,
        }
        for name, end_usd, nominal_return, start_date, start_pln, end_pln, real_end_usd in sorted_results
    ]
)
summary_output = BASE_DIR / "podsumowanie_inwestycji_1000_usd.csv"
summary.to_csv(summary_output, index=False, encoding="utf-8-sig", float_format="%.2f")
print(f"Zapisano podsumowanie: {summary_output}")
print()
print("Wyniki końcowe — sortowanie według nominalnej stopy zwrotu:")
print(
    summary.to_string(
        index=False,
        columns=[
            "Instrument",
            "Data początku",
            "Wartość początkowa (PLN)",
            "Wartość końcowa (USD)",
            "Wartość końcowa (PLN)",
            "Wartość końcowa USD po korekcie inflacji",
            "Stopa zwrotu nominalna (%)",
        ],
        formatters={
            "Wartość początkowa (PLN)": lambda value: f"{value:,.2f}",
            "Wartość końcowa (USD)": lambda value: f"{value:,.2f}",
            "Wartość końcowa (PLN)": lambda value: f"{value:,.2f}",
            "Wartość końcowa USD po korekcie inflacji": lambda value: f"{value:,.2f}",
            "Stopa zwrotu nominalna (%)": lambda value: f"{value:+,.2f}%",
        },
    )
)
