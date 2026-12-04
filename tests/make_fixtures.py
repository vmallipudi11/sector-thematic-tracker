"""Builds SYNTHETIC test inputs in the same formats as the live sources. Not real fund data."""
import json, math, random
from datetime import date, timedelta
from pathlib import Path
random.seed(7)
out = Path(__file__).parent / "fixtures"; (out / "mfapi").mkdir(parents=True, exist_ok=True)
END = date(2026, 12, 3)
funds = [
 # code, AMC, name stem, years of history
 ("900001","Alpha Mutual Fund","Alpha Banking & Financial Services Fund",8),
 ("900002","Beta Mutual Fund","Beta Banking and PSU Equity Fund",6),
 ("900003","Gamma Mutual Fund","Gamma Pharma & Healthcare Fund",9),
 ("900004","Alpha Mutual Fund","Alpha Technology Fund",7),
 ("900005","Delta Mutual Fund","Delta Digital India Fund",4),
 ("900006","Beta Mutual Fund","Beta Infrastructure Fund",10),
 ("900007","Gamma Mutual Fund","Gamma Power & Infra Fund",10),
 ("900008","Delta Mutual Fund","Delta PSU Equity Fund",5),
 ("900009","Alpha Mutual Fund","Alpha India Consumption Fund",6),
 ("900010","Epsilon Mutual Fund","Epsilon Manufacturing Fund",2.5),
 ("900011","Epsilon Mutual Fund","Epsilon MNC Fund",12),
 ("900012","Beta Mutual Fund","Beta ESG Integration Strategy Fund",4),
 ("900013","Gamma Mutual Fund","Gamma Business Cycle Fund",1.5),
 ("900014","Delta Mutual Fund","Delta Innovation Fund",0.4),
 ("900015","Epsilon Mutual Fund","Epsilon Transportation & Logistics Fund",3),
 ("900016","Alpha Mutual Fund","Alpha Special Situations Fund",5),
 ("900017","Zeta Mutual Fund","Zeta Rural Opportunities Fund",2),
 ("900018","Zeta Mutual Fund","Zeta Quant Fund",6),
]
lines = ["Scheme Code;ISIN Div Payout/ ISIN Growth;ISIN Div Reinvestment;Scheme Name;Plan;Option;Net Asset Value;Date", "",
         "Open Ended Schemes(Equity Scheme - Large Cap Fund)", "", "Alpha Mutual Fund", "",
         "800001;INF000X01;-;Alpha Large Cap Fund - Regular Plan - Growth;Regular;Growth;100.0;03-Dec-2026", ""]
bench = {}; perf = []; aum = []
by_amc = {}
for code, amc, stem, yrs in funds: by_amc.setdefault(amc, []).append((code, stem, yrs))
lines += ["Open Ended Schemes(Equity Scheme - Sectoral/ Thematic)", ""]
for amc, lst in by_amc.items():
    lines += [amc, ""]
    for code, stem, yrs in lst:
        drift = random.uniform(0.06, 0.22); vol = random.uniform(0.14, 0.26)
        n = int(yrs * 365); navs = []; v = 10.0
        d0 = END - timedelta(days=n)
        for i in range(n + 1):
            d = d0 + timedelta(days=i)
            if d.weekday() >= 5: continue
            v *= math.exp((drift - vol**2/2)/252 + vol/math.sqrt(252)*random.gauss(0,1))
            navs.append({"date": d.strftime("%d-%m-%Y"), "nav": f"{v:.4f}"})
        navs.reverse()
        json.dump({"meta": {"scheme_code": int(code), "scheme_name": stem + " - Regular Plan - Growth"}, "data": navs, "status": "SUCCESS"},
                  open(out / "mfapi" / f"{code}.json", "w"))
        last = float(navs[0]["nav"])
        lines.append(f"{code};INF{code}R1;-;{stem} - Regular Plan - Growth;Regular;Growth;{last:.4f};03-Dec-2026")
        lines.append(f"{int(code)+50000};INF{code}D1;-;{stem} - Direct Plan - Growth;Direct;Growth;{last*1.05:.4f};03-Dec-2026")
        lines.append(f"{int(code)+60000};INF{code}R2;INF{code}R3;{stem} - Regular Plan - IDCW;Regular;IDCW;{last*0.8:.4f};03-Dec-2026")
        rec = {"schemeName": stem, "benchmark": random.choice(["Nifty Financial Services TRI","BSE Healthcare TRI","Nifty IT TRI","Nifty Infrastructure TRI","Nifty India Consumption TRI","Nifty 500 TRI"]),
               "riskometerScheme": "Very High"}
        for y in (1,3,5):
            rec[f"return{y}YearBenchmark"] = f"{random.uniform(-5, 25):.2f}" if yrs >= y else "-"
            rec[f"return{y}YearRegular"] = None  # leave blank -> pipeline uses its own NAV-based return
            rec[f"return{y}YearDirect"] = None
        rec["return10YearBenchmark"] = "12.00"
        perf.append(rec)
        aum.append({"Scheme_Name": stem + " - Regular Plan - Growth", "AAUM": round(random.uniform(150, 9000)*100*0.6, 2)})
        aum.append({"Scheme_Name": stem + " - Direct Plan - Growth", "AAUM": round(random.uniform(150, 9000)*100*0.4, 2)})
(out / "navall.txt").write_text("\n".join(lines) + "\n")
json.dump(perf, open(out / "performance.json", "w"), indent=1)
json.dump({"_period": "July - September 2026 (SAMPLE)", "data": [{"Category": "Sectoral/Thematic", "schemes": aum}]}, open(out / "aum.json", "w"), indent=1)
print("fixtures written:", len(funds), "funds")
