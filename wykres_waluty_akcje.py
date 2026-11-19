from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.ticker import PercentFormatter

BASE_DIR = Path(__file__).resolve().parent


def load_series(filename: str, name: str, date_column: str = "Data", value_column: str = "Zamkniecie", monthly: bool = False) -> pd.Series:
    df = pd.read_csv(BASE_DIR / filename, comment="#", parse_dates=[date_column])
    series = pd.to_numeric(df.set_index(date_column)[value_column], errors="coerce").dropna()
    series = series[~series.index.duplicated(keep="last")].sort_index()
    if monthly:
        series = series.resample("ME").last().dropna()
    else:
        # Stock CSV dates identify monthly observations, often on the last calendar day.
        series.index = series.index.to_period("M").to_timestamp("M")
    series.name = name
    return series


fx = pd.read_csv(BASE_DIR / "fx_m.csv", comment="#", parse_dates=["Data"])
fx = fx.set_index("Data").sort_index()
fx_monthly = fx[["EUR", "USD"]].apply(pd.to_numeric, errors="coerce").resample("ME").last().dropna(how="all")
fx_monthly = fx_monthly.rename(columns={"EUR": "EUR/PLN", "USD": "USD/PLN"})

stocks_pln = pd.concat(
    [
        load_series("11b_m.csv", "11 bit studios (PLN)"),
        load_series("orcl_us_m.csv", "Oracle (PLN)"),
        load_series("msft_us_m.csv", "Microsoft (PLN)"),
    ],
    axis=1,
).sort_index()

# Convert US-listed stocks using the monthly USD/PLN exchange rate.
stocks_pln["Oracle (PLN)"] = stocks_pln["Oracle (PLN)"] * fx_monthly["USD/PLN"]
stocks_pln["Microsoft (PLN)"] = stocks_pln["Microsoft (PLN)"] * fx_monthly["USD/PLN"]
series = [fx_monthly, stocks_pln]
data = pd.concat(series, axis=1).sort_index()
# Compare all instruments over exactly the same time window, with a common base date.
data = data.dropna(how="any")
if data.empty:
    raise ValueError("Brak wspólnego zakresu dat dla wszystkich plików CSV.")

performance = data.div(data.iloc[0]).sub(1)

fig, ax = plt.subplots(figsize=(14, 8))
for column in performance.columns:
    ax.plot(performance.index, performance[column], label=column, linewidth=1.8)

ax.axhline(0, color="black", linewidth=0.8, alpha=0.7)
ax.set_title(f"Zmiana wartości od {data.index[0]:%Y-%m} — waluty i akcje")
ax.set_xlabel("Data")
ax.set_ylabel("Zmiana względem początku (%)")
ax.yaxis.set_major_formatter(PercentFormatter(xmax=1))
ax.grid(True, alpha=0.25)
ax.legend(loc="best")
fig.tight_layout()
output = BASE_DIR / "wykres_waluty_akcje.png"
fig.savefig(output, dpi=160)
print(f"Zapisano: {output}")
print(f"Wspólny okres: {data.index[0]:%Y-%m} – {data.index[-1]:%Y-%m}")
