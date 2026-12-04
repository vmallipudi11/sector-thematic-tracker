"""
Sectoral & Thematic MF tracker: daily data build.

Pulls everything from public sources, with no manual input:
  1. AMFI daily NAV file (NAVAll.txt): fund universe, scheme codes, AMC, plan/option
  2. mfapi.in NAV history (built on AMFI data): 1M/3M/6M/1Y/2Y/3Y/5Y returns
  3. AMFI Fund Performance (via amfipy): benchmark name + benchmark 1Y/3Y/5Y returns
  4. AMFI Average AUM, scheme-wise (via amfipy): latest quarterly AAUM

Writes docs/data.json, which docs/index.html renders.
Run:  python pipeline/fetch.py            (live)
      python pipeline/fetch.py --offline tests/fixtures   (uses saved sample files)
"""
from __future__ import annotations

import argparse
import csv
import difflib
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULES = json.loads((ROOT / "pipeline" / "rules.json").read_text())
OVERRIDES_FILE = ROOT / "pipeline" / "overrides.csv"
OUT = ROOT / "docs" / "data.json"
DEBUG_DIR = ROOT / "debug"

NAVALL_URL = "https://portal.amfiindia.com/spages/NAVAll.txt"
MFAPI_URL = "https://api.mfapi.in/mf/{code}"
UA = {"User-Agent": "Mozilla/5.0 (sector-thematic-tracker)"}

# (label, months, annualise?)  SEBI convention: < 1 year absolute, >= 1 year CAGR
PERIODS = [("1M", 1, False), ("3M", 3, False), ("6M", 6, False),
           ("1Y", 12, True), ("2Y", 24, True), ("3Y", 36, True), ("5Y", 60, True)]
BENCH_PERIODS = ["1Y", "3Y", "5Y"]  # the periods AMFI publishes benchmark returns for


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# --------------------------------------------------------------------------- helpers
def nk(k: str) -> str:
    """normalise a JSON key for fuzzy lookup"""
    return re.sub(r"[^a-z0-9]", "", str(k).lower())


def num(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("%", "").strip()
    if s in ("", "-", "--", "NA", "N.A.", "na", "null", "None"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


PLAN_WORDS = r"\b(regular|direct|plan|growth|option|idcw|dividend|payout|reinvest(ment)?|div|gr|reg|dir)\b"


def base_name(name: str) -> str:
    """scheme name without plan/option words, for matching across AMFI datasets"""
    s = name.lower().replace("&", " and ")
    s = re.sub(r"\(.*?\)", " ", s)
    s = re.sub(PLAN_WORDS, " ", s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 - months, 12)
    y, m = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(y, m, day)
        except ValueError:
            continue
    raise ValueError(d)


def http_get(url, **kw):
    import requests
    for attempt in range(4):
        try:
            r = requests.get(url, headers=UA, timeout=60, **kw)
            r.raise_for_status()
            return r
        except Exception as e:  # noqa: BLE001
            if attempt == 3:
                raise
            log(f"  retry {attempt + 1} {url}: {e}")
            time.sleep(2 * (attempt + 1))


# --------------------------------------------------------------------------- 1. universe
def parse_navall(text: str):
    """Return regular-growth Sectoral/Thematic rows from AMFI's NAVAll.txt."""
    header_cols = None
    section, amc = "", ""
    rows = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if ";" not in line:
            if re.match(r"^(open|close|interval)\s*ended", line, re.I) or "Schemes(" in line:
                section = line
            else:
                amc = line
            continue
        parts = [p.strip() for p in line.split(";")]
        if header_cols is None and parts[0].lower().startswith("scheme code"):
            header_cols = [nk(p) for p in parts]
            continue
        if not re.search(r"sectoral|thematic", section, re.I):
            continue
        if not re.match(r"^open", section, re.I):
            continue
        cols = header_cols or ["schemecode", "isindivpayoutisingrowth", "isindivreinvestment",
                               "schemename", "netassetvalue", "date"]
        rec = dict(zip(cols, parts))
        name = rec.get("schemename", "")
        plan = rec.get("plan", "")
        option = rec.get("option", "")
        lname = name.lower()
        # share class: Regular plan, Growth option only
        if plan:
            if "regular" not in plan.lower():
                continue
        elif "direct" in lname:
            continue
        opt_text = (option or name).lower()
        if "growth" not in opt_text or re.search(r"idcw|dividend|bonus", opt_text):
            continue
        if re.search(r"segregated", lname):
            continue
        rows.append({
            "code": rec.get("schemecode"),
            "name": name,
            "amc": amc,
            "section": section,
            "nav": num(rec.get("netassetvalue")),
            "nav_date": rec.get("date"),
        })
    # one row per scheme (some schemes list a second growth-like option)
    seen, out = set(), []
    for r in rows:
        k = base_name(r["name"])
        if k in seen:
            continue
        seen.add(k)
        out.append(r)
    return out


def load_overrides():
    ov = {}
    if OVERRIDES_FILE.exists():
        with OVERRIDES_FILE.open() as f:
            for row in csv.DictReader(r for r in f if not r.startswith("#")):
                if row.get("scheme_code"):
                    ov[row["scheme_code"].strip()] = row
    return ov


COMPILED = [(re.compile(r["pattern"], re.I), r) for r in RULES["rules"]]


def classify(fund, overrides):
    o = overrides.get(str(fund["code"]))
    if o:
        return o.get("category") or "Thematic", o.get("sub_category") or RULES["fallback"]["sub"], "override"
    name = re.sub(r"(mutual fund|fund)", " ", fund["name"].lower())
    # strip the AMC brand so e.g. "Tata" / "Mahindra" never trigger a theme
    for w in re.findall(r"[a-z]+", fund["amc"].lower()):
        if w not in ("mutual", "fund", "india", "asset", "management"):
            name = re.sub(rf"\b{w}\b", " ", name)
    sec = fund["section"].lower()
    explicit = None
    if "sectoral" in sec and "thematic" not in sec:
        explicit = "Sectoral"
    elif "thematic" in sec and "sectoral" not in sec:
        explicit = "Thematic"
    for rx, r in COMPILED:
        if rx.search(name):
            return explicit or r["category"], r["sub"], "rule"
    fb = RULES["fallback"]
    return explicit or fb["category"], fb["sub"], "fallback"


# --------------------------------------------------------------------------- 2. returns
def compute_returns(history, as_of: date | None = None):
    """history: list of (date, nav) ascending. Returns dict period -> % or None."""
    if not history:
        return {}, None
    dates = [d for d, _ in history]
    end_d, end_nav = history[-1]
    if as_of and as_of < end_d:
        import bisect
        i = bisect.bisect_right(dates, as_of) - 1
        end_d, end_nav = history[i]
    import bisect
    out = {}
    for label, months, annual in PERIODS:
        tgt = add_months(end_d, months)
        i = bisect.bisect_right(dates, tgt) - 1  # last NAV on/before target
        if i < 0 or (tgt - dates[i]).days > 10 or dates[0] > tgt:
            out[label] = None
            continue
        start_nav = history[i][1]
        if not start_nav:
            out[label] = None
            continue
        g = end_nav / start_nav
        if annual:
            years = (end_d - dates[i]).days / 365.25
            out[label] = round((g ** (1 / years) - 1) * 100, 2) if years > 0 else None
        else:
            out[label] = round((g - 1) * 100, 2)
    return out, end_d


def parse_mfapi(js):
    hist = []
    for row in js.get("data", []):
        try:
            d = datetime.strptime(row["date"], "%d-%m-%Y").date()
            v = float(row["nav"])
        except (KeyError, ValueError):
            continue
        if v > 0:
            hist.append((d, v))
    hist.sort()
    return hist


def fetch_history(code):
    try:
        return parse_mfapi(http_get(MFAPI_URL.format(code=code)).json())
    except Exception as e:  # noqa: BLE001
        log(f"  mfapi failed for {code}: {e}")
        return []


# --------------------------------------------------------------------------- 3. benchmark
def find_key(rec, must, must_not=()):
    for k in rec:
        n = nk(k)
        if all(m in n for m in must) and not any(x in n for x in must_not):
            return k
    return None


def period_key(rec, period, want_bench, plan=None):
    y = period[0]
    pats = [f"{y}yr", f"{y}year", f"{y}y", {"1": "oneyear", "3": "threeyear", "5": "fiveyear"}[y]]
    for k in rec:
        n = nk(k)
        if not any(p in n for p in pats) or re.search(rf"\d{y}y", n):  # avoid 10Y etc.
            continue
        if "risk" in n or "name" in n:
            continue
        is_bench = "bench" in n
        if is_bench != want_bench:
            continue
        if want_bench and ("addl" in n or "additional" in n):
            continue
        if plan and plan not in n and ("regular" in n or "direct" in n):
            continue
        return k
    return None


def normalise_perf(records):
    out = []
    for r in records:
        if not isinstance(r, dict):
            continue
        nkey = find_key(r, ["scheme", "name"]) or find_key(r, ["scheme"], ["code", "id"])
        if not nkey:
            continue
        bname_key = find_key(r, ["benchmark"], ["return", "riskometer", "risk", "1", "3", "5", "addl", "additional"])
        rec = {"name": str(r[nkey]),
               "code": str(r.get(find_key(r, ["scheme", "code"]) or "", "")).strip() or None,
               "bench_name": (str(r[bname_key]).strip() if bname_key and num(r[bname_key]) is None else None),
               "bench": {}, "fund_reg": {}}
        for p in BENCH_PERIODS:
            bk = period_key(r, p, True)
            rec["bench"][p] = num(r.get(bk)) if bk else None
            fk = period_key(r, p, False, plan="regular")
            rec["fund_reg"][p] = num(r.get(fk)) if fk else None
        out.append(rec)
    return out


def fetch_performance(report_date: date):
    """AMFI Fund Performance for every Sectoral/Thematic sub-category id."""
    from amfipy import AMFIClient  # type: ignore
    client = AMFIClient()
    fp = client.fund_performance
    subs = fp.sub_categories(1)  # 1 = Equity
    if isinstance(subs, dict):
        subs = subs.get("subCategoryList") or subs.get("data") or list(subs.values())
    ids = []
    for s in subs or []:
        if not isinstance(s, dict):
            continue
        label = str(s.get("name") or s.get("subCategory") or s)
        if re.search(r"sector|themat", label, re.I):
            sid = s.get("id") or s.get("subCategoryId")
            if sid is not None:
                ids.append((sid, label))
    raw_all = []
    for sid, label in ids:
        d = report_date
        for _ in range(6):  # step back over holidays
            try:
                recs = fp.fetch(maturity_type=1, category=1, sub_category=int(sid),
                                report_date=d.strftime("%d-%b-%Y"))
            except Exception as e:  # noqa: BLE001
                log(f"  performance {label} {d}: {e}")
                recs = []
            if recs:
                log(f"  performance: {label} -> {len(recs)} records ({d})")
                raw_all.extend(recs)
                break
            d -= timedelta(days=1)
    return raw_all, ids


# --------------------------------------------------------------------------- 4. AUM
def walk_scheme_aum(obj, ctx_cat=None, acc=None):
    """Recursively collect (scheme name, aaum) from AMFI's nested AUM JSON."""
    if acc is None:
        acc = []
    if isinstance(obj, list):
        for x in obj:
            walk_scheme_aum(x, ctx_cat, acc)
    elif isinstance(obj, dict):
        nkey = find_key(obj, ["scheme", "name"]) or find_key(obj, ["schemename"])
        akey = (find_key(obj, ["aum", "total"], ["date", "period"]) or find_key(obj, ["aum"], ["date", "period", "fof", "fundoffund"])
                or find_key(obj, ["aum"], ["date", "period"]) or find_key(obj, ["average"]))
        if nkey and akey and num(obj.get(akey)) is not None:
            acc.append((str(obj[nkey]), num(obj[akey])))
        for v in obj.values():
            if isinstance(v, (list, dict)):
                walk_scheme_aum(v, ctx_cat, acc)
    return acc


def fetch_aum():
    from amfipy import AMFIClient  # type: ignore
    aum = AMFIClient().aum
    fys = aum.financial_years() or []

    def year_of(x):
        m = re.findall(r"(20\d\d)", json.dumps(x))
        return max(map(int, m)) if m else 0

    fys = sorted([f for f in fys if isinstance(f, dict)], key=year_of, reverse=True)
    for fy in fys[:2]:
        fy_id = fy.get("id") or fy.get("fyId")
        per = aum.periods(fy_id) or {}
        plist = per.get("periods", per) if isinstance(per, dict) else per
        plist = [p for p in plist if isinstance(p, dict)]
        months = {m: i for i, m in enumerate(
            ["january", "february", "march", "april", "may", "june", "july",
             "august", "september", "october", "november", "december"])}

        def pend(p):
            txt = str(p.get("period", "")).lower()
            ms = [months[w] for w in re.findall(r"[a-z]+", txt) if w in months]
            return (year_of(p), ms[-1] if ms else 0)

        for p in sorted(plist, key=pend, reverse=True):
            pid = p.get("id") or p.get("periodId")
            try:
                data = aum.average_aum_schemewise(fy_id=fy_id, period_id=pid)
            except Exception as e:  # noqa: BLE001
                log(f"  aum {fy_id}/{pid}: {e}")
                continue
            pairs = walk_scheme_aum(data)
            if pairs:
                return data, pairs, str(p.get("period", ""))
    return None, [], None


# --------------------------------------------------------------------------- matching
def build_matcher(names):
    idx = {}
    for i, n in enumerate(names):
        idx.setdefault(base_name(n), []).append(i)
    keys = list(idx)

    def match(name):
        b = base_name(name)
        if b in idx:
            return idx[b]
        close = difflib.get_close_matches(b, keys, n=1, cutoff=0.9)
        return idx[close[0]] if close else []
    return match


# --------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", help="folder with navall.txt, mfapi/<code>.json, performance.json, aum.json")
    ap.add_argument("--limit", type=int, default=0, help="only process N funds (debug)")
    args = ap.parse_args()
    off = Path(args.offline) if args.offline else None
    DEBUG_DIR.mkdir(exist_ok=True)
    status = {}

    # 1. universe
    log("1/4 AMFI NAV file")
    text = (off / "navall.txt").read_text() if off else http_get(NAVALL_URL).text
    funds = parse_navall(text)
    if args.limit:
        funds = funds[: args.limit]
    if not funds:
        raise SystemExit("No Sectoral/Thematic regular-growth schemes found in NAVAll.txt; format may have changed.")
    overrides = load_overrides()
    for f in funds:
        f["category"], f["subcategory"], f["mapped_by"] = classify(f, overrides)
    status["nav"] = f"ok: {len(funds)} funds"
    log(f"  {len(funds)} regular-growth sectoral/thematic funds")

    # 2. NAV history -> returns
    log("2/4 NAV history (mfapi.in)")
    if off:
        def hist_for(code):
            p = off / "mfapi" / f"{code}.json"
            return parse_mfapi(json.loads(p.read_text())) if p.exists() else []
    else:
        hist_for = fetch_history
    with ThreadPoolExecutor(max_workers=8) as ex:
        hists = list(ex.map(hist_for, [f["code"] for f in funds]))
    latest = max((h[-1][0] for h in hists if h), default=None)
    for f, h in zip(funds, hists):
        f["returns"], end_d = compute_returns(h)
        f["nav_date"] = end_d.isoformat() if end_d else None
        f["inception_nav_date"] = h[0][0].isoformat() if h else None
        f["stale"] = bool(latest and end_d and (latest - end_d).days > 7)
    status["history"] = f"ok: {sum(1 for h in hists if h)}/{len(funds)} funds with history"

    # 3. benchmark returns
    log("3/4 AMFI fund performance (benchmarks)")
    perf = []
    try:
        if off:
            raw = json.loads((off / "performance.json").read_text())
        else:
            raw, ids = fetch_performance(latest or date.today())
            log(f"  sub-category ids used: {ids}")
        (DEBUG_DIR / "performance_sample.json").write_text(json.dumps(raw[:3], indent=1, default=str))
        perf = normalise_perf(raw)
        status["performance"] = f"ok: {len(perf)} records"
    except Exception as e:  # noqa: BLE001
        status["performance"] = f"failed: {e}"
        log(f"  performance failed: {e}")
    by_code = {p["code"]: p for p in perf if p.get("code")}
    match = build_matcher([p["name"] for p in perf])
    matched = 0
    for f in funds:
        p = by_code.get(str(f["code"]))
        if not p:
            hits = match(f["name"])
            p = perf[hits[0]] if hits else None
        f["bench_name"] = p["bench_name"] if p else None
        f["bench"] = {k: (p["bench"].get(k) if p else None) for k in BENCH_PERIODS}
        f["excess"] = {}
        for k in BENCH_PERIODS:
            b = f["bench"][k]
            # prefer AMFI's own regular-plan return (same report date as the benchmark)
            fr = p["fund_reg"].get(k) if p else None
            if fr is None:
                fr = f["returns"].get(k)
            f["excess"][k] = round(fr - b, 2) if (b is not None and fr is not None) else None
        matched += bool(p)
    status["benchmark_match"] = f"{matched}/{len(funds)} funds matched"

    # 4. AUM
    log("4/4 AMFI average AUM (quarterly)")
    aum_period = None
    try:
        if off:
            raw_aum = json.loads((off / "aum.json").read_text())
            pairs, aum_period = walk_scheme_aum(raw_aum), raw_aum.get("_period") if isinstance(raw_aum, dict) else None
        else:
            raw_aum, pairs, aum_period = fetch_aum()
        (DEBUG_DIR / "aum_sample.json").write_text(json.dumps(pairs[:10], indent=1))
        totals = {}
        for n, v in pairs:  # sum all plans of a scheme -> total scheme AAUM
            totals[base_name(n)] = totals.get(base_name(n), 0) + v
        keys = list(totals)
        hit = 0
        for f in funds:
            b = base_name(f["name"])
            if b not in totals:
                c = difflib.get_close_matches(b, keys, n=1, cutoff=0.9)
                b = c[0] if c else None
            f["aum_cr"] = totals[b] if b else None
            hit += b is not None
        # AMFI has historically reported AAUM in Rs lakh. Sector funds are ~Rs 100-20,000 cr,
        # so a median above 50,000 among our funds means lakh -> convert to crore.
        vals = sorted(f["aum_cr"] for f in funds if f["aum_cr"])
        div = 100.0 if vals and vals[len(vals) // 2] > 50000 else 1.0
        for f in funds:
            if f["aum_cr"] is not None:
                f["aum_cr"] = round(f["aum_cr"] / div, 1)
        status["aum"] = f"ok: {hit}/{len(funds)} matched ({aum_period})"
    except Exception as e:  # noqa: BLE001
        status["aum"] = f"failed: {e}"
        log(f"  aum failed: {e}")
        for f in funds:
            f.setdefault("aum_cr", None)

    out = {
        "sample": bool(off),
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "nav_date": latest.isoformat() if latest else None,
        "aum_period": aum_period,
        "periods": [p[0] for p in PERIODS],
        "bench_periods": BENCH_PERIODS,
        "status": status,
        "funds": [{k: f.get(k) for k in (
            "code", "name", "amc", "category", "subcategory", "mapped_by", "nav", "nav_date",
            "inception_nav_date", "stale", "aum_cr", "returns", "bench_name", "bench", "excess")}
            for f in funds],
    }
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(out, separators=(",", ":")))
    log(json.dumps(status, indent=1))
    log(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
