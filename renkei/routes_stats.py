"""集計・分析・年報"""
import datetime as dt
import math

from bottle import request, redirect, abort

from .core import (app, render, current_user, login_required, audit, flash, form_str, query_str, get_int,
                   fiscal_year_of, fiscal_months, month_range, add_months, parse_date)
from .models import StatVariable, MonthlyFigure, RateDefinition, Referral, ReverseReferral, ReplyLetter, Facility, db
from .stats import (period_table, period_total_rates, svg_chart, svg_hbar, referral_counts_by, reverse_counts_by,
                    new_sources, dormant_sources)


def _fy():
    return _number("fy", fiscal_year_of(dt.date.today()), 1000, 9997)


def _number(key, default, low=1, high=600):
    try:
        value = int(query_str(key) or default)
        if low <= value <= high:
            return value
    except ValueError:
        pass
    abort(400, f"{key} は {low}〜{high} の整数で指定してください")


def _reply_kpi(start, end):
    """返書の期限内送付率など（期限が期間内のもの）"""
    q = ReplyLetter.select().where(ReplyLetter.due_date.between(start, end) & (ReplyLetter.status != "not_needed"))
    total = q.count()
    on_time = sum(1 for r in q if r.status == "sent" and r.sent_date and r.sent_date <= r.due_date)
    late = sum(1 for r in q if r.status == "sent" and r.sent_date and r.sent_date > r.due_date)
    open_ = sum(1 for r in q if r.status in ("pending", "written"))
    days = [(r.sent_date - r.referral.visit_date).days for r in q if r.status == "sent" and r.sent_date and r.referral.visit_date]
    return {"total": total, "on_time": on_time, "late": late, "open": open_,
            "rate": round(on_time / total * 100, 1) if total else None,
            "avg_days": round(sum(days) / len(days), 1) if days else None}


@app.route("/stats")
@login_required("stats.view")
def stats_monthly():
    fy = _fy()
    months = fiscal_months(fy)
    today = dt.date.today()
    cur = f"{today.year:04d}-{today.month:02d}"
    months_shown = [m for m in months if m <= cur] or months[:1]
    defs, rows = period_table(months_shown)
    totals, total_vars = period_total_rates(months_shown, rows)
    variables = list(StatVariable.select().order_by(StatVariable.sort))
    labels = [m[5:] + "月" for m in months_shown]
    rate_chart = svg_chart(labels, [(r["definition"].name, [row["rates"][i]["value"] for row in rows]) for i, r in enumerate(rows[0]["rates"])] if rows and rows[0]["rates"] else [], kind="line", unit="%")
    count_chart = svg_chart(labels, [("紹介受付", [row["vars"]["ref_received"] for row in rows]), ("逆紹介", [row["vars"]["rev_count"] for row in rows])], kind="bar")
    missing = [row["ym"] for row in rows if None in row["vars"].values()]
    s, _ = month_range(months_shown[0])
    _, e = month_range(months_shown[-1])
    return render("stats.html", fy=fy, rows=rows, defs=defs, totals=totals, total_vars=total_vars, variables=variables,
                  rate_chart=rate_chart, count_chart=count_chart, missing=missing, reply_kpi=_reply_kpi(s, min(e, today)),
                  title="紹介率・月次集計")


@app.route("/stats/input", method=["GET", "POST"])
@login_required("stats.input")
def stats_input():
    fy = _fy()
    months = fiscal_months(fy)
    manual = list(StatVariable.select().where(StatVariable.kind == "manual").order_by(StatVariable.sort))
    if request.method == "POST":
        n = 0
        with db.atomic():
            for ym in months:
                for v in manual:
                    key = f"{ym}__{v.key}"
                    if key not in request.forms:
                        continue
                    raw = form_str(key)
                    if raw == "":
                        MonthlyFigure.delete().where((MonthlyFigure.ym == ym) & (MonthlyFigure.variable == v.key)).execute()
                        continue
                    try:
                        val = float(raw.replace(",", ""))
                    except ValueError:
                        abort(400, f"{ym} {v.label} は数値を入力してください")
                    if not math.isfinite(val) or not 0 <= val <= 1e15:
                        abort(400, f"{ym} {v.label} の値が範囲外です")
                    MonthlyFigure.insert(ym=ym, variable=v.key, value=val).on_conflict(
                        conflict_target=[MonthlyFigure.ym, MonthlyFigure.variable], update={MonthlyFigure.value: val}).execute()
                    n += 1
        audit("update", "monthly_figure", fy, f"{fy}年度 手入力値 {n}件")
        flash(f"{fy}年度の手入力値を保存しました")
        redirect(f"/stats?fy={fy}")
    values = {(f.ym, f.variable): f.value for f in MonthlyFigure.select().where(MonthlyFigure.ym.in_(months))}
    return render("stats_input.html", fy=fy, months=months, manual=manual, values=values, title="月次手入力値")


@app.route("/analysis")
@login_required("stats.view")
def analysis():
    today = dt.date.today()
    dfrom = parse_date(query_str("from")) or add_months(today.replace(day=1), -11)
    dto = parse_date(query_str("to")) or today
    axis = query_str("axis", "facility")
    lim = 30
    ref_items = referral_counts_by(axis, dfrom, dto)
    rev_items = reverse_counts_by(axis if axis != "kind" else "facility", dfrom, dto)
    # 紹介・逆紹介をまとめた表
    combined = {}
    for k, v in ref_items:
        combined.setdefault(k, [0, 0])[0] = v
    for k, v in rev_items:
        combined.setdefault(k, [0, 0])[1] = v
    table = sorted(combined.items(), key=lambda kv: (-kv[1][0], -kv[1][1]))
    # 月次推移（直近24か月）
    months = []
    d = add_months(today.replace(day=1), -23)
    for _ in range(24):
        months.append(f"{d.year:04d}-{d.month:02d}")
        d = add_months(d, 1)
    ref_m, rev_m = [], []
    for ym in months:
        s, e = month_range(ym)
        ref_m.append(Referral.select().where(Referral.received_date.between(s, e) & (Referral.status != "cancelled")).count())
        rev_m.append(ReverseReferral.select().where(ReverseReferral.date.between(s, e)).count())
    trend = svg_chart([m[2:].replace("-", "/") for m in months], [("紹介", ref_m), ("逆紹介", rev_m)], kind="line")
    # 前年同期比（ランキング上位の増減を見る）
    py_from, py_to = add_months(dfrom, -12), add_months(dto, -12)
    prev = dict(referral_counts_by(axis, py_from, py_to))
    return render("analysis.html", dfrom=dfrom, dto=dto, axis=axis, ref_bar=svg_hbar(ref_items, lim), rev_bar=svg_hbar(rev_items, lim),
                  table=table, prev=prev, trend=trend, title="分析・ランキング",
                  axes=[("facility", "医療機関別"), ("area", "地域別"), ("department", "診療科別"), ("kind", "施設種別")])


@app.route("/relations")
@login_required("stats.view")
def relations():
    months = _number("months", get_int("dormant_months", 6))
    min_count = _number("min", get_int("dormant_min_count", 2), 1, 525600)
    new_m = _number("new_months", get_int("new_source_months", 12))
    dormant = dormant_sources(months, min_count)
    news = new_sources(new_m)
    # 連携登録しているのに紹介がない
    since = add_months(dt.date.today(), -12)
    active_ids = Referral.select(Referral.facility).where(Referral.received_date >= since)
    silent_registered = list(Facility.select().where((Facility.is_registered == True) & (Facility.status == "active") & (Facility.id.not_in(active_ids))).order_by(Facility.kana))  # noqa
    if request.query.get("print") == "1":
        audit("print", "relations", "", "訪問先リスト")
    return render("relations.html", dormant=dormant, news=news, months=months, min_count=min_count, new_m=new_m,
                  silent=silent_registered, printing=request.query.get("print") == "1", title="新規・途絶の連携先")


@app.route("/reports/annual")
@login_required("stats.view")
def annual_report():
    fy = _fy()
    months = fiscal_months(fy)
    defs, rows = period_table(months)
    totals, total_vars = period_total_rates(months, rows)
    s, _ = month_range(months[0])
    _, e = month_range(months[-1])
    variables = list(StatVariable.select().order_by(StatVariable.sort))
    labels = [m[5:] + "月" for m in months]
    rate_chart = svg_chart(labels, [(r["definition"].name, [row["rates"][i]["value"] for row in rows]) for i, r in enumerate(rows[0]["rates"])] if rows[0]["rates"] else [], kind="line", unit="%", height=200)
    count_chart = svg_chart(labels, [("紹介", [row["vars"]["ref_received"] for row in rows]), ("逆紹介", [row["vars"]["rev_count"] for row in rows])], kind="bar", height=200)
    top_ref = referral_counts_by("facility", s, e, 20)
    top_rev = reverse_counts_by("facility", s, e, 20)
    by_area = referral_counts_by("area", s, e)
    by_dept = referral_counts_by("department", s, e)
    rev_dept = dict(reverse_counts_by("department", s, e))
    prev_s, prev_e = add_months(s, -12), s - dt.timedelta(days=1)
    prev_ref = Referral.select().where(Referral.received_date.between(prev_s, prev_e) & (Referral.status != "cancelled")).count()
    prev_rev = ReverseReferral.select().where(ReverseReferral.date.between(prev_s, prev_e)).count()
    new_count = sum(1 for n in new_sources(12, e) if s <= n["first"] <= e)
    audit("print", "annual_report", fy, f"{fy}年度 年報")
    return render("annual.html", fy=fy, rows=rows, defs=defs, totals=totals, total_vars=total_vars, variables=variables,
                  rate_chart=rate_chart, count_chart=count_chart, top_ref=top_ref, top_rev=top_rev, by_area=by_area,
                  by_dept=by_dept, rev_dept=rev_dept, prev_ref=prev_ref, prev_rev=prev_rev, new_count=new_count,
                  reply_kpi=_reply_kpi(s, min(e, dt.date.today())), title=f"{fy}年度 地域医療連携 年報")
