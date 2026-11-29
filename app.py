import os
from datetime import date, timedelta

import pandas as pd
import plotly.express as px
import psycopg2
import streamlit as st


st.set_page_config(
    page_title="Dashboard Harga Cabai PIHPS",
    page_icon="🌶️",
    layout="wide",
)

TABLE_NAME = "pihps_weekly_prices"
CITIES = [
    "Gunungsitoli",
    "Medan",
    "Padangsidimpuan",
    "Pematangsiantar",
    "Sibolga",
]


def get_database_url():
    """Ambil URL database dari environment atau Streamlit secrets."""
    for key in ("DATAWAREHOUSE_URL", "DATABASE_URL", "DB_PUSAT"):
        value = os.getenv(key)
        if value:
            return value

    try:
        return st.secrets["datawarehouse"]["url"]
    except Exception:
        pass

    try:
        return st.secrets["database"]["url"]
    except Exception:
        return None


@st.cache_data(ttl=300, show_spinner="Mengambil data harga dari PostgreSQL...")
def load_data(database_url):
    if not database_url:
        raise RuntimeError(
            "URL database belum disetel. Tambahkan DATAWAREHOUSE_URL "
            "di environment atau secrets Streamlit."
        )

    conn = psycopg2.connect(database_url)
    try:
        # Cari nama kolom harga agar dashboard bisa menyesuaikan skema tabel.
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT column_name
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = %s
                """,
                (TABLE_NAME,),
            )
            columns = {row[0] for row in cur.fetchall()}

        possible_price_columns = (
            "avg_price",
            "average_price",
            "weekly_avg_price",
            "price",
            "harga",
        )
        price_column = next(
            (column for column in possible_price_columns if column in columns),
            None,
        )

        required = {"city", "commodity", "week_start", "market_type"}
        missing = required - columns
        if missing:
            raise RuntimeError(
                f"Tabel public.{TABLE_NAME} belum memiliki kolom: "
                + ", ".join(sorted(missing))
            )
        if not price_column:
            raise RuntimeError(
                f"Kolom harga tidak ditemukan di public.{TABLE_NAME}. "
                "Periksa nama kolom harga pada sync.py."
            )

        # Nama kolom harga dipilih hanya dari daftar nama kolom yang dikenal.
        query = f"""
            SELECT city, commodity, week_start, market_type,
                   "{price_column}" AS avg_price
            FROM public.{TABLE_NAME}
            ORDER BY week_start DESC
        """
        df = pd.read_sql_query(query, conn)
    finally:
        conn.close()
          filtered = df[
    df["city"].isin(selected_cities)
    & df["commodity"].isin(selected_commodities)
    & df["market_type"].isin(selected_market_types)
].copy()

if isinstance(date_range, tuple) and len(date_range) == 2:
    start_date, end_date = date_range
    filtered = filtered[
        filtered["week_start"].dt.date.between(start_date, end_date)
    ]
if filtered.empty:
    st.warning("Tidak ada data untuk kombinasi filter yang dipilih.")
    st.stop()

latest_week = filtered["week_start"].max()
latest_data = filtered[filtered["week_start"] == latest_week]
latest_average = latest_data["avg_price"].mean()
previous_weeks = filtered[filtered["week_start"] < latest_week]["week_start"]
previous_week = previous_weeks.max() if not previous_weeks.empty else None

if previous_week is not None:
    previous_average = filtered.loc[
        filtered["week_start"] == previous_week, "avg_price"
    ].mean()
    if pd.notna(previous_average) and previous_average != 0:
        change_pct = (latest_average - previous_average) / previous_average * 100
    else:
        change_pct = None
else:
    change_pct = None

col1, col2, col3, col4 = st.columns(4)
col1.metric("Rata-rata harga terbaru", rupiah(latest_average))
col2.metric(
    "Perubahan dari minggu sebelumnya",
    f"{change_pct:+.1f}%" if change_pct is not None else "Belum tersedia",
)
col3.metric("Minggu data terbaru", latest_week.strftime("%d %b %Y"))
col4.metric("Jumlah catatan", f"{len(filtered):,}".replace(",", "."))

st.subheader("Tren harga cabai mingguan")
trend = (
    filtered.groupby(["week_start", "city", "commodity"], as_index=False)["avg_price"]
    .mean()
)
fig = px.line(
    trend,
    x="week_start",
    y="avg_price",
    color="city",
    line_dash="commodity",
    markers=True,
    labels={
        "week_start": "Minggu",
        "avg_price": "Harga (Rp/kg)",
        "city": "Kota",
        "commodity": "Komoditas",
    },
)
fig.update_layout(legend_title_text="Kota / komoditas", hovermode="x unified")
fig.update_yaxes(tickprefix="Rp ", separatethousands=True)
st.plotly_chart(fig, use_container_width=True)

left, right = st.columns(2)

with left:
    st.subheader("Perbandingan harga antar kota")
    city_comparison = (
        latest_data.groupby(["city", "commodity"], as_index=False)["avg_price"]
        .mean()
    )
    bar = px.bar(
        city_comparison,
        x="city",
        y="avg_price",
        color="commodity",
        barmode="group",
        labels={
            "city": "Kota",
            "avg_price": "Harga (Rp/kg)",
            "commodity": "Komoditas",
        },
    )
    bar.update_yaxes(tickprefix="Rp ", separatethousands=True)
    st.plotly_chart(bar, use_container_width=True)

with right:
    st.subheader("Rata-rata harga per komoditas")
    commodity_comparison = (
        latest_data.groupby("commodity", as_index=False)["avg_price"].mean()
    )
    pie = px.pie(
        commodity_comparison,
        names="commodity",
        values="avg_price",
        hole=0.45,
        labels={"commodity": "Komoditas", "avg_price": "Rata-rata harga"},
    )
    st.plotly_chart(pie, use_container_width=True)

st.subheader("Data harga mingguan")
display_df = filtered.sort_values(
    ["week_start", "city", "commodity"], ascending=[False, True, True]
).copy()
display_df["week_start"] = display_df["week_start"].dt.strftime("%Y-%m-%d")
display_df["avg_price"] = display_df["avg_price"].apply(rupiah)
display_df = display_df.rename(
    columns={
        "city": "Kota",
        "commodity": "Komoditas",
        "week_start": "Awal minggu",
        "market_type": "Jenis pasar",
        "avg_price": "Harga rata-rata",
    }
)
st.dataframe(display_df, use_container_width=True, hide_index=True)

csv_data = filtered.to_csv(index=False).encode("utf-8-sig")
st.download_button(
    "⬇️ Unduh data terfilter (CSV)",
    data=csv_data,
    file_name="harga_cabai_pihps.csv",
    mime="text/csv",
)
