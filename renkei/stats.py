"""集計エンジン：自動集計変数・算出式（版つき）・SVGグラフ"""
import ast
import datetime as dt
import operator
import math
from collections import Counter

from peewee import fn

from .models import (Referral, ReverseReferral, MonthlyFigure, RateDefinition, RateVersion, StatVariable,
                     Facility)
from .core import month_range, add_months

# ----------------------------------------------------------------- 安全な算出式評価
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


class FormulaError(ValueError):
    pass


def _eval(node, vars_):
    if isinstance(node, ast.Expression):
        return _eval(node.body, vars_)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id not in vars_:
            raise FormulaError(f"未定義の変数: {node.id}")
        v = vars_[node.id]
        if v is None:
            raise FormulaError(f"未入力: {node.id}")
        return float(v)
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left, vars_), _eval(node.right, vars_)
        if isinstance(node.op, ast.Div) and right == 0:
            raise ZeroDivisionError
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        v = _eval(node.operand, vars_)
        return -v if isinstance(node.op, ast.USub) else v
    raise FormulaError("使える記号は 変数名・数値・+ - * / ( ) だけです")


def eval_formula(expr, vars_):
    if len(expr) > 512:
        raise FormulaError("算出式は512文字以内で入力してください")
    try:
        tree = ast.parse(expr.strip(), mode="eval")
        result = _eval(tree, vars_)
    except (SyntaxError, RecursionError, OverflowError):
        raise FormulaError("式の書き方または数値が不正です")
    if not math.isfinite(result):
        raise FormulaError("計算結果が範囲外です")
    return result


def validate_formula(expr):
    keys = {v.key: 1 for v in StatVariable.select()}
    try:
        eval_formula(expr, keys)
    except ZeroDivisionError:
        # 試算値が偶然ゼロでも右辺以降の変数・演算子を検査する
        tree = ast.parse(expr.strip(), mode="eval")
        for node in ast.walk(tree):
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
                if isinstance(node.right, ast.Constant) and node.right.value == 0:
                    raise FormulaError("0で割ることはできません")
                node.op = ast.Add()
        _eval(tree, keys)


# ----------------------------------------------------------------- 自動集計


def _count(q):
    return q.count()


def auto_variables(ym):
    start, end = month_range(ym)
    R = Referral
    out = {
        "ref_received": _count(R.select().where(R.received_date.between(start, end) & (R.status != "cancelled"))),
        "ref_visited": _count(R.select().where(R.visit_date.between(start, end) & (R.status == "visited"))),
        "ref_first": _count(R.select().where(R.visit_date.between(start, end) & (R.status == "visited") & (R.is_first_visit == True))),  # noqa
        "ref_emergency": _count(R.select().where(R.visit_date.between(start, end) & (R.status == "visited") & (R.is_emergency == True))),  # noqa
        "ref_noshow": _count(R.select().where(R.appointment_date.between(start, end) & (R.status == "no_show"))),
        "rev_count": _count(ReverseReferral.select().where(ReverseReferral.date.between(start, end))),
        "rev_letter": _count(ReverseReferral.select().where(ReverseReferral.date.between(start, end) & ReverseReferral.letter_sent_date.is_null(False))),
    }
    return out


def month_variables(ym):
    vars_ = {v.key: None for v in StatVariable.select()}
    vars_.update(auto_variables(ym))
    manual_entered = set()
    for f in MonthlyFigure.select().where(MonthlyFigure.ym == ym):
        vars_[f.variable] = f.value
        manual_entered.add(f.variable)
    return vars_, manual_entered


def version_for(defn, ym):
    start, _ = month_range(ym)
    q = (RateVersion.select().where((RateVersion.definition == defn) & (RateVersion.valid_from <= start) &
                                    ((RateVersion.valid_to.is_null()) | (RateVersion.valid_to >= start)))
         .order_by(RateVersion.valid_from.desc()))
    return q.first()


def compute_rates(ym, vars_=None, definitions=None):
    if vars_ is None:
        vars_, _ = month_variables(ym)
    definitions = definitions or list(RateDefinition.select().where(RateDefinition.active == True).order_by(RateDefinition.sort))  # noqa
    results = []
    for d in definitions:
        v = version_for(d, ym)
        r = {"definition": d, "version": v, "value": None, "error": ""}
        if not v:
            r["error"] = "適用版なし"
        else:
            try:
                num = eval_formula(v.numerator, vars_)
                den = eval_formula(v.denominator, vars_)
                r["value"] = None if den == 0 else round(num / den * v.multiplier, 1)
                if r["value"] is not None and not math.isfinite(r["value"]):
                    r["value"] = None
                    raise FormulaError("計算結果が範囲外です")
                r["num"], r["den"] = num, den
                if den == 0:
                    r["error"] = "分母が0"
            except ZeroDivisionError:
                r["error"] = "0除算"
            except FormulaError as e:
                r["error"] = str(e)
        results.append(r)
    return results


def period_table(months):
    """月ごとの変数と率の表"""
    defs = list(RateDefinition.select().where(RateDefinition.active == True).order_by(RateDefinition.sort))  # noqa
    rows = []
    for ym in months:
        vars_, entered = month_variables(ym)
        rows.append({"ym": ym, "vars": vars_, "entered": entered, "rates": compute_rates(ym, vars_, defs)})
    return defs, rows


def period_total_rates(months, rows):
    """期間合計で率を再計算（月の率の平均ではなく、分子分母を合算）"""
    total = {key: None for key in rows[0]["vars"]}
    for row in rows:
        for key, value in row["vars"].items():
            if value is not None:
                total[key] = (total[key] or 0) + value
    rates = []
    for i, last in enumerate(rows[-1]["rates"]):
        valid = [row["rates"][i] for row in rows if "den" in row["rates"][i]]
        result = {"definition": last["definition"], "value": None, "version": None,
                  "error": "算出対象月なし"}
        if valid:
            versions = {item["version"].id for item in valid}
            result["version"] = valid[-1]["version"] if len(versions) == 1 else None
            den = sum(item["den"] for item in valid)
            num = sum(item["num"] * item["version"].multiplier for item in valid)
            if den and math.isfinite(den) and math.isfinite(num / den):
                result["value"] = round(num / den, 1)
                result["error"] = f"{len(valid)}/{len(rows)}か月を集計"
            else:
                result["error"] = "分母が0または計算範囲外"
        rates.append(result)
    return rates, total


# ----------------------------------------------------------------- 分析


def referral_counts_by(field, start, end, limit=None):
    """紹介件数（受付日基準・取消除く）の集計"""
    R = Referral
    base = R.select().where(R.received_date.between(start, end) & (R.status != "cancelled"))
    c = Counter()
    for r in base:
        if field == "facility":
            key = r.facility.name if r.facility_id else "（紹介元未登録）"
        elif field == "area":
            key = (r.facility.area or "（地域未設定）") if r.facility_id else "（紹介元未登録）"
        elif field == "department":
            key = r.department.name if r.department_id else "（未設定）"
        elif field == "kind":
            key = r.facility.kind if r.facility_id else "（紹介元未登録）"
        else:
            key = "-"
        c[key] += 1
    items = c.most_common(limit)
    return items


def reverse_counts_by(field, start, end, limit=None):
    RR = ReverseReferral
    c = Counter()
    for r in RR.select().where(RR.date.between(start, end)):
        if field == "facility":
            key = r.facility.name if r.facility_id else "（逆紹介先未登録）"
        elif field == "area":
            key = (r.facility.area or "（地域未設定）") if r.facility_id else "（逆紹介先未登録）"
        elif field == "department":
            key = r.department.name if r.department_id else "（未設定）"
        else:
            key = "-"
        c[key] += 1
    return c.most_common(limit)


def facility_monthly(facility_id, months):
    out = []
    for ym in months:
        s, e = month_range(ym)
        ref = Referral.select().where((Referral.facility == facility_id) & Referral.received_date.between(s, e) & (Referral.status != "cancelled")).count()
        rev = ReverseReferral.select().where((ReverseReferral.facility == facility_id) & ReverseReferral.date.between(s, e)).count()
        out.append((ym, ref, rev))
    return out


def new_sources(months_back, today=None):
    """直近N か月に初めて紹介があった連携先"""
    today = today or dt.date.today()
    since = add_months(today, -months_back)
    q = (Referral.select(Referral.facility, fn.MIN(Referral.received_date).alias("first"), fn.COUNT(Referral.id).alias("cnt"))
         .where(Referral.facility.is_null(False) & (Referral.status != "cancelled") & (Referral.received_date <= today))
         .group_by(Referral.facility))
    out = []
    for r in q:
        if r.first and parse_d(r.first) >= since:
            out.append({"facility": Facility.get_by_id(r.facility_id), "first": parse_d(r.first), "count": r.cnt})
    out.sort(key=lambda x: x["first"], reverse=True)
    return out


def dormant_sources(months, min_count, today=None):
    """以前は紹介があったが、直近Nか月紹介が途絶えている連携先（訪問先候補）"""
    today = today or dt.date.today()
    cutoff = add_months(today, -months)
    lookback = add_months(cutoff, -12)
    q = (Referral.select(Referral.facility, fn.MAX(Referral.received_date).alias("last"), fn.COUNT(Referral.id).alias("cnt"))
         .where(Referral.facility.is_null(False) & (Referral.status != "cancelled") & (Referral.received_date >= lookback))
         .group_by(Referral.facility))
    out = []
    for r in q:
        last = parse_d(r.last)
        if last and last < cutoff:
            f = Facility.get_by_id(r.facility_id)
            if f.status != "active":
                continue
            prev = Referral.select().where((Referral.facility == f) & Referral.received_date.between(lookback, cutoff) & (Referral.status != "cancelled")).count()
            if prev >= min_count:
                from .models import ContactLog
                lc = ContactLog.select().where(ContactLog.facility == f).order_by(ContactLog.date.desc()).first()
                out.append({"facility": f, "last": last, "prev_count": prev, "last_contact": lc,
                            "days": (today - last).days})
    out.sort(key=lambda x: -x["prev_count"])
    return out


def parse_d(v):
    if v is None:
        return None
    if isinstance(v, dt.date):
        return v
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


# ----------------------------------------------------------------- SVG グラフ（外部ライブラリ不要）
PALETTE = ["#2f6db5", "#d9822b", "#3a9a6c", "#a64ca6", "#c94a4a", "#5b6b7a"]


def _esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def svg_chart(labels, series, kind="bar", height=240, unit="", y_max=None):
    """series: [(名前, [値...]), ...]  kind: bar / line"""
    w, h = 720, height
    pl, pr, pt, pb = 46, 12, 14, 34
    cw, ch = w - pl - pr, h - pt - pb
    vals = [v for _, vs in series for v in vs if v is not None]
    vmax = y_max or max(1, max(vals, default=1))
    # きりのいい上限
    raw = vmax / 4
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
    tick = 10 * mag
    for step in (1, 2, 2.5, 5, 10):
        if step * mag >= raw:
            tick = step * mag
            break
    top = tick * math.ceil(vmax / tick)
    n = max(len(labels), 1)
    parts = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" xmlns="http://www.w3.org/2000/svg">']
    for i in range(int(round(top / tick)) + 1):
        yv = tick * i
        y = pt + ch - ch * yv / top
        parts.append(f'<line x1="{pl}" x2="{w - pr}" y1="{y:.1f}" y2="{y:.1f}" class="grid"/>')
        lab = f"{yv:g}"
        parts.append(f'<text x="{pl - 6}" y="{y + 4:.1f}" text-anchor="end" class="axis">{lab}</text>')
    slot = cw / n
    for i, lab in enumerate(labels):
        x = pl + slot * i + slot / 2
        if n <= 14 or i % 2 == 0:
            parts.append(f'<text x="{x:.1f}" y="{h - 12}" text-anchor="middle" class="axis">{_esc(lab)}</text>')
    ns = max(len(series), 1)
    for si, (name, vs) in enumerate(series):
        color = PALETTE[si % len(PALETTE)]
        if kind == "bar":
            bw = min(slot * 0.8 / ns, 28)
            for i, v in enumerate(vs):
                if v is None:
                    continue
                x = pl + slot * i + slot / 2 - bw * ns / 2 + bw * si
                bh = ch * v / top
                parts.append(f'<rect x="{x:.1f}" y="{pt + ch - bh:.1f}" width="{bw - 2:.1f}" height="{bh:.1f}" rx="2" fill="{color}"><title>{_esc(name)} {_esc(labels[i])}: {v:g}{unit}</title></rect>')
        else:
            pts = []
            for i, v in enumerate(vs):
                if v is None:
                    continue
                x = pl + slot * i + slot / 2
                y = pt + ch - ch * v / top
                pts.append((x, y, v, i))
            if pts:
                d = " ".join(f"{'M' if k == 0 else 'L'}{x:.1f},{y:.1f}" for k, (x, y, _, _) in enumerate(pts))
                parts.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="2.5"/>')
                for x, y, v, i in pts:
                    parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="{color}"><title>{_esc(name)} {_esc(labels[i])}: {v:g}{unit}</title></circle>')
    parts.append("</svg>")
    legend = "".join(f'<span class="lg"><i style="background:{PALETTE[i % len(PALETTE)]}"></i>{_esc(nm)}</span>' for i, (nm, _) in enumerate(series))
    return f'<div class="chartbox">{"".join(parts)}<div class="legend">{legend}</div></div>'


def svg_hbar(items, max_items=15):
    """ランキング用の横棒（items: [(ラベル, 値)]）"""
    items = items[:max_items]
    if not items:
        return '<p class="muted">データがありません</p>'
    vmax = max(v for _, v in items) or 1
    rows = []
    for lab, v in items:
        pct = v / vmax * 100
        rows.append(f'<div class="hbar"><span class="hl">{_esc(lab)}</span><span class="hb"><i style="width:{pct:.1f}%"></i></span><span class="hv">{v}</span></div>')
    return '<div class="hbars">' + "".join(rows) + "</div>"
