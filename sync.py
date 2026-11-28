        if value:
            return value
    raise RuntimeError(
        "Database URL belum diatur. Tambahkan DATAWAREHOUSE_URL "
        "atau DB_PUSAT pada GitHub Secrets dan workflow env."
    )


def get_connection():
    return psycopg2.connect(
        get_database_url(),
        connect_timeout=20,
        sslmode="require",
        application_name="SIM_PETANI_PIHPS_SYNC",
    )


def create_table(conn):
    sql = """
    CREATE TABLE IF NOT EXISTS pihps_weekly_prices (
        id BIGSERIAL PRIMARY KEY,
        city VARCHAR(100) NOT NULL,
        commodity VARCHAR(150) NOT NULL,
        week_start DATE NOT NULL,
        week_end DATE NOT NULL,
        average_price NUMERIC(14, 2) NOT NULL,
        observation_count INTEGER NOT NULL,
        market_type VARCHAR(50) NOT NULL DEFAULT 'Pasar Tradisional',
        source VARCHAR(100) NOT NULL DEFAULT 'PIHPS Bank Indonesia',
        updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE (city, commodity, week_start, market_type)
    );
    """
    with conn.cursor() as cur:
        cur.execute(sql)
    conn.commit()

# =========================================================
# 3. REQUEST PIHPS
# =========================================================

def request_pihps(endpoint, params=None):
    url = urllib.parse.urljoin(PIHPS_BASE_URL, endpoint)
    if params:
        url += "?" + urllib.parse.urlencode(params)

    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json, text/plain, */*",
            "X-Requested-With": "XMLHttpRequest",
            "User-Agent": "Mozilla/5.0",
        },
    )

    with urllib.request.urlopen(request, timeout=60) as response:
        body = response.read().decode("utf-8-sig")

    try:
        result = json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            "PIHPS tidak mengembalikan JSON. Endpoint atau format respons mungkin berubah."
        ) from exc

    if isinstance(result, list):
        return result
    if isinstance(result, dict) and isinstance(result.get("data"), list):
        return result["data"]
    raise RuntimeError("Format respons PIHPS tidak dikenali.")

# =========================================================
# 4. REFERENSI PROVINSI DAN KOTA
# =========================================================

def normalize_name(value):
    value = str(value or "").lower().strip()
    for prefix in ("kota ", "kabupaten "):
        if value.startswith(prefix):
            value = value[len(prefix):]
    return "".join(ch for ch in value if ch.isalnum())


def get_province_id():
    provinces = request_pihps("GetRefProvince")
    for province in provinces:
        if normalize_name(province.get("name")) == normalize_name("Sumatera Utara"):
            return str(province["id"])
    raise RuntimeError("Provinsi Sumatera Utara tidak ditemukan di PIHPS.")


def get_city_references(province_id):
    return request_pihps(
        "GetRefRegency",
        {"price_type_id": PRICE_TYPE_ID, "ref_prov_id": province_id},
    )


def find_city(city_name, city_references):
    wanted = normalize_name(city_name)
    for item in city_references:
        api_name = item.get("name", "")
        if normalize_name(api_name) == wanted:
            return str(item["id"]), api_name
    available = ", ".join(str(item.get("name", "")) for item in city_references)
    raise RuntimeError(
        f"Kota '{city_name}' tidak ditemukan. Referensi PIHPS: {available}"
    )
  
    daily_prices = []
    for row in rows:
        if not isinstance(row, dict) or str(row.get("level", "")) != "2":
            continue

        commodity = str(row.get("name", "")).strip()
        if not any(k in commodity.lower() for k in COMMODITY_KEYWORDS):
            continue

        for column, raw_value in row.items():
            price_date = parse_date_column(column)
            if price_date is None or not (week_start <= price_date <= week_end):
                continue

            price = parse_price(raw_value)
            if price is None:
                continue

            daily_prices.append(
                {
                    "city": city_name,
                    "commodity": commodity,
                    "price_date": price_date,
                    "price": price,
                }
            )
    return daily_prices

# =========================================================
# 8. HITUNG RATA-RATA MINGGUAN
# =========================================================

def calculate_weekly_prices(daily_prices):
    groups = {}
    for item in daily_prices:
        key = (item["city"], item["commodity"])
        groups.setdefault(key, []).append(item["price"])

    weekly = []
    for (city, commodity), prices in groups.items():
        average = sum(prices, Decimal("0")) / Decimal(len(prices))
        weekly.append(
            {
                "city": city,
                "commodity": commodity,
                "average_price": average.quantize(Decimal("0.01")),
                "observation_count": len(prices),
            }
        )
    return weekly

# =========================================================
# 9. SIMPAN / UPDATE DATABASE
# =========================================================

def save_weekly_data(conn, weekly_data, week_start, week_end):
    sql = """
    INSERT INTO pihps_weekly_prices (
        city, commodity, week_start, week_end,
        average_price, observation_count, market_type,
        source, updated_at
    )
    VALUES (
        %s, %s, %s, %s, %s, %s,
        'Pasar Tradisional', 'PIHPS Bank Indonesia', CURRENT_TIMESTAMP
    )
    ON CONFLICT (city, commodity, week_start, market_type)
    DO UPDATE SET
        week_end = EXCLUDED.week_end,
        average_price = EXCLUDED.average_price,
        observation_count = EXCLUDED.observation_count,
        updated_at = CURRENT_TIMESTAMP;
    """
    with conn.cursor() as cur:
        for item in weekly_data:
            cur.execute(
                sql,
                (
                    item["city"], item["commodity"], week_start, week_end,
                    item["average_price"], item["observation_count"],
                ),
            )
    conn.commit()

# =========================================================
# 10. JALANKAN SINKRONISASI
# =========================================================

def main():
    print("SIM-PETANI SUMUT - PIHPS WEEKLY SYNC")
    week_start, week_end = get_week_period()
    print(f"Periode: {week_start} sampai {week_end}")

    province_id = get_province_id()
    city_references = get_city_references(province_id)
    all_daily_prices = []

    for city_name in CITY_NAMES:
        print(f"Mengambil data: {city_name}")
        city_id, api_city_name = find_city(city_name, city_references)
        daily_prices = get_daily_prices(
            api_city_name, city_id, week_start, week_end
        )
        print(f"  Data harian ditemukan: {len(daily_prices)}")
        all_daily_prices.extend(daily_prices)

    weekly_data = calculate_weekly_prices(all_daily_prices)
    if not weekly_data:
        raise RuntimeError(
            "Tidak ada data harga cabai ditemukan. Periksa endpoint, "
            "format respons PIHPS, nama komoditas, dan periode."
        )

    conn = get_connection()
    try:
        create_table(conn)
        save_weekly_data(conn, weekly_data, week_start, week_end)
    finally:
        conn.close()

    print(f"Berhasil menyimpan {len(weekly_data)} baris harga mingguan.")


if __name__ == "__main__":
    main()
