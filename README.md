# RTD Trend Analytics (Oracle + Streamlit)

RTD 지시 건별로 아래 구간 리드타임을 분석하기 위한 예시 구현입니다.

- END_WAFER → RTD 지시
- RTD 지시 → 작업물 도착
- 작업물 도착 → 작업 시작
- END_WAFER → 작업 시작 (총 리드타임)

장비 모델/층 정보/재공 제품/PGM 전환 여부 기준으로 다각도 분석이 가능하며,
일별/주별/월별 트렌드를 지원합니다.

## 파일 구성

- `oracle_rtd_trend_schema.sql`  
  Oracle 기준 DDL + 분석 뷰(`vw_rtd_flow_analytics`) + 일/주/월 집계 MV(`mv_rtd_trend_dwm`)
- `streamlit_rtd_trend.py`  
  대시보드 UI (필터, KPI, 트렌드 차트, 집계/상세 테이블)
- `requirements-streamlit.txt`  
  Streamlit 실행 의존성

## 1) Oracle 스키마 생성

Oracle 접속 후 아래 스크립트를 실행하세요.

```sql
@oracle_rtd_trend_schema.sql
```

## 2) Streamlit 실행

```bash
pip install -r requirements-streamlit.txt
export ORACLE_USER=<user>
export ORACLE_PASSWORD=<password>
export ORACLE_DSN=<host:port/service_name>
streamlit run streamlit_rtd_trend.py
```

> Oracle 접속 정보가 없으면 앱은 샘플(mock) 데이터로 자동 실행됩니다.

## 3) 주요 UI 기능

- 기간 선택(시작일/종료일)
- 집계 단위 선택(일별/주별/월별)
- 다중 필터: 장비 모델, 층 정보, 제품, PGM 전환 여부
- KPI 요약
- 선택 지표 트렌드 라인 차트
- 버킷별 집계 테이블 + 건별 상세 테이블

