import sys
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import fetch as F

def line(start, end, v0, daily):
    out, d, v = [], start, v0
    while d <= end:
        out.append((d, v)); v *= daily; d += timedelta(days=1)
    return out

def test_returns_exact():
    end = date(2026, 12, 3)
    h = line(date(2020, 1, 1), end, 10.0, 1.0)  # flat NAV -> 0 everywhere
    r, _ = F.compute_returns(h)
    assert all(v == 0 for v in r.values())
    # NAV doubles exactly over the last 2 years: 2Y CAGR = 41.42 %
    h = [(date(2024, 12, 3), 10.0), (end, 20.0)]
    r, _ = F.compute_returns(h)
    assert abs(r["2Y"] - 41.42) < 0.05 and r["1Y"] is None and r["3Y"] is None

def test_short_periods_absolute_and_weekend_lookup():
    end = date(2026, 12, 3)               # Thursday
    h = [(date(2026, 11, 2), 100.0), (date(2026, 12, 1), 104.0), (end, 105.0)]  # no NAV on 3-Nov
    r, _ = F.compute_returns(h)
    assert r["1M"] == 5.0                 # uses last NAV on/before 3-Nov (2-Nov)
    assert r["3M"] is None                # fund too young

def test_navall_filters_regular_growth_only():
    txt = (Path(__file__).parent / "fixtures" / "navall.txt").read_text()
    rows = F.parse_navall(txt)
    assert rows and all("Regular" in r["name"] and "Growth" in r["name"] for r in rows)
    assert not any("Large Cap" in r["name"] for r in rows)

def test_classify_ignores_amc_brand():
    f = {"code": "1", "name": "Tata Ethical Fund - Regular Plan - Growth", "amc": "Tata Mutual Fund",
         "section": "Open Ended Schemes(Equity Scheme - Sectoral/ Thematic)"}
    assert F.classify(f, {})[:2] == ("Thematic", "Ethical / Shariah")
    f = {"code": "2", "name": "Quant Momentum Fund - Growth", "amc": "Quant Mutual Fund", "section": "Open Ended Schemes(Equity Scheme - Thematic Fund)"}
    assert F.classify(f, {})[:2] == ("Thematic", "Momentum")
    f = {"code": "3", "name": "XYZ Power & Infra Fund - Regular - Growth", "amc": "XYZ Mutual Fund", "section": "Open Ended Schemes(Equity Scheme - Sectoral Fund)"}
    assert F.classify(f, {})[:2] == ("Sectoral", "Infrastructure")  # explicit AMFI label wins

def test_benchmark_keys():
    rec = {"schemeName": "A", "benchmark": "Nifty IT TRI", "return1YearRegular": "12.5", "return1YearDirect": "13.9",
           "return1YearBenchmark": "10.0", "return10YearBenchmark": "9", "return3YearBenchmark": "-", "additionalBenchmark1Year": "8"}
    n = F.normalise_perf([rec])[0]
    assert n["bench_name"] == "Nifty IT TRI" and n["bench"]["1Y"] == 10.0 and n["bench"]["3Y"] is None
    assert n["fund_reg"]["1Y"] == 12.5

def test_snake_case_keys():
    rec = {"Scheme_Name": "A", "Scheme_Code": "5", "Returns_1yr": "11", "Benchmark_Returns_1yr": "7", "Additional_Benchmark_Returns_1yr": "6"}
    n = F.normalise_perf([rec])[0]
    assert n["bench"]["1Y"] == 7.0 and n["fund_reg"]["1Y"] == 11.0 and n["code"] == "5"
