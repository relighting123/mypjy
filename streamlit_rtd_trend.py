import os
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Tuple

import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

try:
    import oracledb
except Exception:  # pragma: no cover - import guard for local demo mode
    oracledb = None


GRAIN_TO_TRUNC = {
    "일별": "",
    "주별": ", 'IW'",
    "월별": ", 'MM'",
}

GRAIN_LABEL = {"일별": "D", "주별": "W", "월별": "M"}

METRIC_COLUMNS = [
    ("avg_m_end_to_rtd", "END_WAFER → RTD 지시 (평균, 분)"),
    ("avg_m_rtd_to_arrival", "RTD 지시 → 작업물 도착 (평균, 분)"),
    ("avg_m_arrival_to_start", "작업물 도착 → 작업 시작 (평균, 분)"),
    ("avg_m_end_to_start", "END_WAFER → 작업 시작 (평균, 분)"),
]


def _build_in_clause(column_name: str, values: Iterable[str], bind_prefix: str, binds: Dict) -> str:
    values = list(values)
    if not values:
        return "1 = 1"
    place_holders = []
    for idx, value in enumerate(values):
        key = f"{bind_prefix}_{idx}"
        binds[key] = value
        place_holders.append(f":{key}")
    return f"{column_name} IN ({', '.join(place_holders)})"


def _load_mock_data() -> pd.DataFrame:
    rng = np.random.default_rng(7)
    days = pd.date_range(end=pd.Timestamp.today().normalize(), periods=180, freq="D")
    records = []
    models = ["ETCH-01", "ETCH-02", "CVD-10", "CVD-20"]
    layers = ["M1", "M2", "VIA", "POLY"]
    products = ["P-A100", "P-B200", "P-C300"]

    for day in days:
        for _ in range(rng.integers(8, 20)):
            end_ts = day + pd.Timedelta(minutes=int(rng.integers(0, 1440)))
            end_to_rtd = int(max(1, rng.normal(12, 4)))
            rtd_to_arr = int(max(1, rng.normal(18, 8)))
            arr_to_start = int(max(1, rng.normal(25, 10)))
            rtd_ts = end_ts + pd.Timedelta(minutes=end_to_rtd)
            arr_ts = rtd_ts + pd.Timedelta(minutes=rtd_to_arr)
            start_ts = arr_ts + pd.Timedelta(minutes=arr_to_start)
            records.append(
                {
                    "lot_id": f"L{rng.integers(1000, 9000)}",
                    "wafer_id": f"W{rng.integers(1, 25):02d}",
                    "product_code": rng.choice(products),
                    "end_equipment_model": rng.choice(models),
                    "end_layer_code": rng.choice(layers),
                    "pgm_change_yn": rng.choice(["Y", "N"], p=[0.15, 0.85]),
                    "end_wafer_ts": end_ts,
                    "rtd_instruction_ts": rtd_ts,
                    "work_arrival_ts": arr_ts,
                    "work_start_ts": start_ts,
                    "m_end_to_rtd": float(end_to_rtd),
                    "m_rtd_to_arrival": float(rtd_to_arr),
                    "m_arrival_to_start": float(arr_to_start),
                    "m_end_to_start": float(end_to_rtd + rtd_to_arr + arr_to_start),
                }
            )
    return pd.DataFrame(records)


@st.cache_resource(show_spinner=False)
def get_oracle_connection():
    if oracledb is None:
        return None

    user = os.getenv("ORACLE_USER")
    password = os.getenv("ORACLE_PASSWORD")
    dsn = os.getenv("ORACLE_DSN")
    if not (user and password and dsn):
        return None

    return oracledb.connect(user=user, password=password, dsn=dsn)


@st.cache_data(show_spinner=False, ttl=300)
def load_distinct_filters():
    conn = get_oracle_connection()
    if conn is None:
        df = _load_mock_data()
        return {
            "models": sorted(df["end_equipment_model"].unique().tolist()),
            "layers": sorted(df["end_layer_code"].unique().tolist()),
            "products": sorted(df["product_code"].unique().tolist()),
            "pgm_change": ["Y", "N"],
        }

    sql = """
        SELECT
            end_equipment_model,
            end_layer_code,
            product_code,
            pgm_change_yn
        FROM vw_rtd_flow_analytics
    """
    all_df = pd.read_sql(sql, con=conn)
    return {
        "models": sorted(all_df["END_EQUIPMENT_MODEL"].dropna().unique().tolist()),
        "layers": sorted(all_df["END_LAYER_CODE"].dropna().unique().tolist()),
        "products": sorted(all_df["PRODUCT_CODE"].dropna().unique().tolist()),
        "pgm_change": sorted(all_df["PGM_CHANGE_YN"].dropna().unique().tolist()),
    }


def load_trend_data(
    start_date: date,
    end_date: date,
    grain_label: str,
    models: List[str],
    layers: List[str],
    products: List[str],
    pgm_changes: List[str],
) -> Tuple[pd.DataFrame, pd.DataFrame, bool]:
    conn = get_oracle_connection()
    if conn is None:
        return _mock_filtered_data(start_date, end_date, grain_label, models, layers, products, pgm_changes)

    binds: Dict = {
        "from_ts": datetime.combine(start_date, datetime.min.time()),
        "to_ts": datetime.combine(end_date + timedelta(days=1), datetime.min.time()),
    }
    where_clauses = [
        "end_wafer_ts >= :from_ts",
        "end_wafer_ts < :to_ts",
        _build_in_clause("end_equipment_model", models, "model", binds),
        _build_in_clause("end_layer_code", layers, "layer", binds),
        _build_in_clause("product_code", products, "product", binds),
        _build_in_clause("pgm_change_yn", pgm_changes, "pgm", binds),
    ]
    trunc_suffix = GRAIN_TO_TRUNC[grain_label]

    trend_sql = f"""
        WITH base AS (
            SELECT
                TRUNC(end_wafer_ts{trunc_suffix}) AS bucket_ts,
                m_end_to_rtd,
                m_rtd_to_arrival,
                m_arrival_to_start,
                m_end_to_start
            FROM vw_rtd_flow_analytics
            WHERE {' AND '.join(where_clauses)}
        )
        SELECT
            bucket_ts,
            COUNT(*) AS event_count,
            ROUND(AVG(m_end_to_rtd), 2) AS avg_m_end_to_rtd,
            ROUND(MEDIAN(m_end_to_rtd), 2) AS median_m_end_to_rtd,
            ROUND(PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY m_end_to_rtd), 2) AS p90_m_end_to_rtd,
            ROUND(AVG(m_rtd_to_arrival), 2) AS avg_m_rtd_to_arrival,
            ROUND(MEDIAN(m_rtd_to_arrival), 2) AS median_m_rtd_to_arrival,
            ROUND(PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY m_rtd_to_arrival), 2) AS p90_m_rtd_to_arrival,
            ROUND(AVG(m_arrival_to_start), 2) AS avg_m_arrival_to_start,
            ROUND(MEDIAN(m_arrival_to_start), 2) AS median_m_arrival_to_start,
            ROUND(PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY m_arrival_to_start), 2) AS p90_m_arrival_to_start,
            ROUND(AVG(m_end_to_start), 2) AS avg_m_end_to_start,
            ROUND(MEDIAN(m_end_to_start), 2) AS median_m_end_to_start,
            ROUND(PERCENTILE_CONT(0.9) WITHIN GROUP (ORDER BY m_end_to_start), 2) AS p90_m_end_to_start
        FROM base
        GROUP BY bucket_ts
        ORDER BY bucket_ts
    """

    detail_sql = f"""
        SELECT
            lot_id,
            wafer_id,
            product_code,
            end_equipment_model,
            end_layer_code,
            pgm_change_yn,
            end_wafer_ts,
            rtd_instruction_ts,
            work_arrival_ts,
            work_start_ts,
            m_end_to_rtd,
            m_rtd_to_arrival,
            m_arrival_to_start,
            m_end_to_start
        FROM vw_rtd_flow_analytics
        WHERE {' AND '.join(where_clauses)}
        ORDER BY end_wafer_ts DESC
        FETCH FIRST 5000 ROWS ONLY
    """

    trend_df = pd.read_sql(trend_sql, con=conn, params=binds)
    detail_df = pd.read_sql(detail_sql, con=conn, params=binds)
    trend_df.columns = [c.lower() for c in trend_df.columns]
    detail_df.columns = [c.lower() for c in detail_df.columns]
    return trend_df, detail_df, False


def _mock_filtered_data(
    start_date: date,
    end_date: date,
    grain_label: str,
    models: List[str],
    layers: List[str],
    products: List[str],
    pgm_changes: List[str],
) -> Tuple[pd.DataFrame, pd.DataFrame, bool]:
    df = _load_mock_data()
    mask = (df["end_wafer_ts"] >= pd.Timestamp(start_date)) & (df["end_wafer_ts"] < pd.Timestamp(end_date) + pd.Timedelta(days=1))
    if models:
        mask &= df["end_equipment_model"].isin(models)
    if layers:
        mask &= df["end_layer_code"].isin(layers)
    if products:
        mask &= df["product_code"].isin(products)
    if pgm_changes:
        mask &= df["pgm_change_yn"].isin(pgm_changes)

    detail_df = df.loc[mask].copy()
    if grain_label == "일별":
        detail_df["bucket_ts"] = detail_df["end_wafer_ts"].dt.floor("D")
    elif grain_label == "주별":
        detail_df["bucket_ts"] = detail_df["end_wafer_ts"].dt.to_period("W-MON").dt.start_time
    else:
        detail_df["bucket_ts"] = detail_df["end_wafer_ts"].dt.to_period("M").dt.start_time

    def p90(series: pd.Series) -> float:
        return float(np.percentile(series, 90)) if not series.empty else np.nan

    trend_df = (
        detail_df.groupby("bucket_ts", as_index=False)
        .agg(
            event_count=("lot_id", "count"),
            avg_m_end_to_rtd=("m_end_to_rtd", "mean"),
            median_m_end_to_rtd=("m_end_to_rtd", "median"),
            p90_m_end_to_rtd=("m_end_to_rtd", p90),
            avg_m_rtd_to_arrival=("m_rtd_to_arrival", "mean"),
            median_m_rtd_to_arrival=("m_rtd_to_arrival", "median"),
            p90_m_rtd_to_arrival=("m_rtd_to_arrival", p90),
            avg_m_arrival_to_start=("m_arrival_to_start", "mean"),
            median_m_arrival_to_start=("m_arrival_to_start", "median"),
            p90_m_arrival_to_start=("m_arrival_to_start", p90),
            avg_m_end_to_start=("m_end_to_start", "mean"),
            median_m_end_to_start=("m_end_to_start", "median"),
            p90_m_end_to_start=("m_end_to_start", p90),
        )
        .sort_values("bucket_ts")
    )
    trend_df = trend_df.round(2)
    return trend_df, detail_df.sort_values("end_wafer_ts", ascending=False).head(5000), True


def main():
    st.set_page_config(page_title="RTD Trend Dashboard", layout="wide")
    st.title("RTD 지시/작업 시작 리드타임 트렌드")
    st.caption("END_WAFER → RTD 지시 → 작업물 도착 → 작업 시작 구간을 장비/층/제품/PGM 전환 기준으로 분석")

    filters = load_distinct_filters()
    today = date.today()

    with st.sidebar:
        st.header("조회 조건")
        start_date = st.date_input("시작일", value=today - timedelta(days=30))
        end_date = st.date_input("종료일", value=today)
        grain_label = st.selectbox("집계 단위", options=["일별", "주별", "월별"], index=0)
        models = st.multiselect("장비 모델", options=filters["models"])
        layers = st.multiselect("층 정보", options=filters["layers"])
        products = st.multiselect("재공 제품", options=filters["products"])
        pgm_changes = st.multiselect("PGM 전환 여부", options=filters["pgm_change"], default=filters["pgm_change"])

    if start_date > end_date:
        st.error("시작일은 종료일보다 작거나 같아야 합니다.")
        st.stop()

    trend_df, detail_df, is_mock = load_trend_data(
        start_date=start_date,
        end_date=end_date,
        grain_label=grain_label,
        models=models,
        layers=layers,
        products=products,
        pgm_changes=pgm_changes,
    )

    if is_mock:
        st.warning(
            "Oracle 연결 정보(ORACLE_USER / ORACLE_PASSWORD / ORACLE_DSN)가 없어 샘플 데이터로 동작 중입니다.",
            icon="⚠️",
        )

    top_kpi_1, top_kpi_2, top_kpi_3, top_kpi_4 = st.columns(4)
    total_count = int(trend_df["event_count"].sum()) if not trend_df.empty else 0
    avg_end_to_start = float(trend_df["avg_m_end_to_start"].mean()) if not trend_df.empty else 0.0
    avg_end_to_rtd = float(trend_df["avg_m_end_to_rtd"].mean()) if not trend_df.empty else 0.0
    avg_arr_to_start = float(trend_df["avg_m_arrival_to_start"].mean()) if not trend_df.empty else 0.0

    top_kpi_1.metric("조회 건수", f"{total_count:,}")
    top_kpi_2.metric("END→START 평균(분)", f"{avg_end_to_start:.2f}")
    top_kpi_3.metric("END→RTD 평균(분)", f"{avg_end_to_rtd:.2f}")
    top_kpi_4.metric("도착→시작 평균(분)", f"{avg_arr_to_start:.2f}")

    if trend_df.empty:
        st.info("조건에 해당하는 데이터가 없습니다.")
        return

    st.subheader(f"{grain_label} 트렌드")
    metric_map = {label: col for col, label in METRIC_COLUMNS}
    selected_metric_label = st.selectbox("차트 지표", list(metric_map.keys()), index=3)
    selected_col = metric_map[selected_metric_label]

    fig = px.line(
        trend_df,
        x="bucket_ts",
        y=selected_col,
        markers=True,
        title=f"{selected_metric_label} 트렌드 ({GRAIN_LABEL[grain_label]})",
    )
    fig.update_layout(xaxis_title="버킷 시점", yaxis_title="분(min)")
    st.plotly_chart(fig, use_container_width=True)

    with st.expander("버킷별 집계 테이블", expanded=True):
        st.dataframe(trend_df, use_container_width=True, hide_index=True)

    with st.expander("건별 상세 테이블 (최대 5,000건)", expanded=False):
        st.dataframe(detail_df, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
