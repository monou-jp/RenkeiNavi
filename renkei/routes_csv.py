"""CSV取込（列マッピング）・CSV出力"""
import csv
import math
import datetime as dt
import io
import json
import os
import re
import secrets

from bottle import request, response, redirect, abort

from .core import (app, render, current_user, login_required, audit, flash, form_str, form_int, query_str, has_cap,
                   parse_date, DATA_DIR, fiscal_months, add_months)
from .models import (CsvMapping, Facility, Referral, ReverseReferral, ReplyLetter, MonthlyFigure, StatVariable,
                     ContactLog, AuditLog, EventInvite, db)
from .services import (referral_from_dict, get_or_create_patient, find_facility, find_department, find_physician,
                       choices)

TMP_DIR = os.path.join(DATA_DIR, "tmp")

# 取込対象ごとの項目定義 (key, 表示名, 型, 必須)
FIELDS = {
    "facility": [
        ("name", "名称", "str", True), ("kana", "カナ", "str", False), ("kind", "種別", "str", False),
        ("code", "医療機関コード", "str", False), ("postal", "郵便番号", "str", False), ("address", "所在地", "str", False),
        ("area", "地域", "str", False), ("phone", "電話", "str", False), ("fax", "FAX", "str", False),
        ("email", "メール", "str", False), ("representative", "院長・管理者", "str", False),
        ("departments", "標榜科", "str", False), ("is_registered", "連携登録", "bool", False),
        ("registered_date", "連携登録日", "date", False), ("send_dm", "案内送付", "bool", False), ("notes", "メモ", "str", False),
    ],
    "referral": [
        ("received_date", "受付日", "date", False), ("route", "受付経路", "str", False),
        ("facility_name", "紹介元", "str", False), ("facility_doctor", "紹介元医師", "str", False),
        ("patient_no", "カルテID", "str", True), ("patient_name", "患者氏名", "str", False),
        ("patient_kana", "カナ", "str", False), ("sex", "性別", "str", False), ("birthdate", "生年月日", "date", False),
        ("department", "診療科", "str", False), ("physician", "担当医", "str", False), ("purpose", "紹介目的", "str", False),
        ("appointment_date", "受診予定日", "date", False), ("visit_date", "受診日", "date", False),
        ("status", "状態", "status", False), ("is_first_visit", "初診", "bool", False), ("is_emergency", "救急搬送", "bool", False),
        ("note", "メモ", "str", False),
    ],
    "reverse": [
        ("date", "逆紹介日", "date", True), ("patient_no", "カルテID", "str", True), ("patient_name", "患者氏名", "str", False),
        ("department", "診療科", "str", False), ("physician", "当院医師", "str", False),
        ("facility_name", "逆紹介先", "str", False), ("facility_doctor", "逆紹介先医師", "str", False),
        ("reason", "理由", "str", False), ("letter_sent_date", "紹介状送付日", "date", False),
        ("report_received_date", "受診報告受領日", "date", False), ("note", "メモ", "str", False),
    ],
    "monthly": [("ym", "年月", "ym", True)],  # 変数は動的に追加
}
TARGET_LABELS = {"facility": "連携先台帳", "referral": "紹介", "reverse": "逆紹介", "monthly": "月次手入力値（初診患者数など）"}
TRUE_WORDS = {"1", "true", "yes", "y", "○", "◯", "はい", "有", "あり", "初診", "登録", "済", "on", "t"}
STATUS_WORDS = {"予約済": "booked", "予約": "booked", "受診済": "visited", "受診": "visited", "来院": "visited",
                "未受診": "no_show", "キャンセル": "cancelled", "取消": "cancelled"}


def fields_for(target):
    if target == "monthly":
        return FIELDS["monthly"] + [(v.key, v.label, "float", False) for v in StatVariable.select().where(StatVariable.kind == "manual").order_by(StatVariable.sort)]
    return FIELDS[target]


def read_csv_bytes(raw, encoding="auto"):
    if encoding not in {"auto", "utf-8-sig", "cp932"}:
        raise ValueError("文字コードはUTF-8かShift_JISを選択してください")
    encs = ["utf-8-sig", "cp932"] if encoding == "auto" else [encoding]
    last = None
    for enc in encs:
        try:
            text = raw.decode(enc)
            rows = []
            cells = 0
            for row in csv.reader(io.StringIO(text), strict=True):
                cells += len(row)
                if len(rows) >= 50001 or len(row) > 512 or cells > 1000000:
                    raise ValueError("CSVは見出しを除く5万行、512列、計100万セル以内に分割してください")
                rows.append(row)
            if rows:
                labels = [x.strip() for x in rows[0] if x.strip()]
                if len(labels) != len(set(labels)):
                    raise ValueError("CSVの列名が重複しています")
            return rows, enc
        except csv.Error as e:
            raise ValueError("CSV形式または項目の長さを確認してください") from e
        except UnicodeDecodeError as e:
            last = e
    raise ValueError(f"文字コードを判別できません（{last}）")


def convert(value, typ, date_fmt):
    v = (value or "").strip()
    if typ == "date":
        if not v:
            return None
        if date_fmt:
            try:
                return dt.datetime.strptime(v, date_fmt).date()
            except ValueError:
                pass
        d = parse_date(v)
        if d is None:
            m = re.match(r"^(R|令和|H|平成)\s*(\d+)[./年-](\d+)[./月-](\d+)", v)
            if m:
                base = 2018 if m.group(1) in ("R", "令和") else 1988
                d = dt.date(base + int(m.group(2)), int(m.group(3)), int(m.group(4)))
        if d is None:
            raise ValueError(f"日付として読めません：{v}")
        return d
    if typ == "bool":
        return v.lower() in TRUE_WORDS
    if typ == "status":
        if v and v not in STATUS_WORDS and v not in Referral.STATUS_LABELS:
            raise ValueError("不明な紹介状態です")
        return STATUS_WORDS.get(v, v)
    if typ == "float":
        if v == "":
            return None
        number = float(v.replace(",", ""))
        if not math.isfinite(number) or not 0 <= number <= 1e15:
            raise ValueError("0以上10の15乗以下の数値を指定してください")
        return number
    if typ == "ym":
        m = re.fullmatch(r"(\d{4})[-/年.]?(\d{1,2})月?", v)
        if not m or int(m[1]) == 0 or not 1 <= int(m[2]) <= 12:
            raise ValueError(f"年月として読めません：{v}")
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
    return v


def map_rows(rows, target, mapping, value_map, date_fmt):
    """CSVの行 → 正規化済みの辞書のリスト。(行番号, dict, errors)"""
    if not rows:
        return []
    header = [h.strip() for h in rows[0]]
    idx = {h: i for i, h in enumerate(header)}
    out = []
    flds = fields_for(target)
    for n, row in enumerate(rows[1:], start=2):
        if not any(c.strip() for c in row):
            continue
        d, errs = {}, []
        for key, label, typ, req in flds:
            col = mapping.get(key)
            raw = ""
            if col and col in idx and idx[col] < len(row):
                raw = row[idx[col]]
            if key in value_map and raw.strip() in value_map[key]:
                raw = value_map[key][raw.strip()]
            try:
                val = convert(raw, typ, date_fmt)
            except (ValueError, OverflowError) as e:
                errs.append(f"{label}：{e}")
                val = None
            if req and (val is None or val == ""):
                errs.append(f"{label}が空です")
            if col and col in idx:
                d[key] = val
        if target == "referral" and d.get("status") == "visited" and not d.get("visit_date"):
            errs.append("受診済の紹介には受診日が必要です")
        out.append((n, d, errs))
    return out


def import_key_for(d, key_columns):
    keys = [k.strip() for k in (key_columns or "").split(",") if k.strip()]
    if not keys:
        return ""
    return "|".join(str(d.get(k, "")) for k in keys)


# ------------------------------------------------------------------ 画面
@app.route("/csv")
@login_required(any_caps=["csv.import", "csv.export"])
def csv_home():
    mappings = list(CsvMapping.select().order_by(CsvMapping.target, CsvMapping.name))
    if not has_cap(current_user(), "referral.edit"):
        mappings = [m for m in mappings if m.target == "monthly"]
    return render("csv.html", mappings=mappings, targets=TARGET_LABELS, fields=FIELDS, title="CSV取込・出力")


@app.post("/csv/import/upload")
@login_required("csv.import")
def csv_upload():
    up = request.files.get("file")
    target = form_str("target")
    if target != "monthly" and not has_cap(current_user(), "referral.edit"):
        abort(403)
    if not up or target not in TARGET_LABELS:
        flash("ファイルと取込対象を選んでください", "err")
        redirect("/csv")
    raw = up.file.read()
    if len(raw) > 15 * 1024 * 1024:
        flash("ファイルが大きすぎます（15MBまで）", "err")
        redirect("/csv")
    try:
        rows, enc = read_csv_bytes(raw, form_str("encoding") or "auto")
    except ValueError as e:
        flash(str(e), "err")
        redirect("/csv")
    if len(rows) < 2:
        flash("データ行がありません", "err")
        redirect("/csv")
    os.makedirs(TMP_DIR, exist_ok=True)
    # 古い一時ファイルを掃除（1日以上前）
    for fn in os.listdir(TMP_DIR):
        p = os.path.join(TMP_DIR, fn)
        if not re.fullmatch(r"[0-9a-f]{24}\.(csv|json)", fn):
            continue
        try:
            if os.path.getmtime(p) < dt.datetime.now().timestamp() - 86400:
                os.remove(p)
        except FileNotFoundError:
            pass
    token = secrets.token_hex(12)
    with open(os.path.join(TMP_DIR, token + ".json"), "w", encoding="utf-8") as f:
        json.dump({"target": target, "encoding": enc, "filename": up.raw_filename, "user": current_user().id,
                   "mapping_id": form_int("mapping_id")}, f, ensure_ascii=False)
    with open(os.path.join(TMP_DIR, token + ".csv"), "wb") as f:
        f.write(raw)
    audit("import_upload", target, "", f"{up.raw_filename} {len(rows) - 1}行 {enc}", patient_related=target in ("referral", "reverse"))
    redirect(f"/csv/import/{token}")


def _load_tmp(token):
    if not re.fullmatch(r"[0-9a-f]{24}", token):
        abort(404)
    meta_p = os.path.join(TMP_DIR, token + ".json")
    if not os.path.isfile(meta_p) or os.path.getmtime(meta_p) < dt.datetime.now().timestamp() - 86400:
        flash("一時ファイルの有効期限が切れました。もう一度アップロードしてください。", "err")
        redirect("/csv")
    meta = json.load(open(meta_p, encoding="utf-8"))
    if meta["user"] != current_user().id:
        abort(403)
    raw = open(os.path.join(TMP_DIR, token + ".csv"), "rb").read()
    rows, _ = read_csv_bytes(raw, meta["encoding"])
    return meta, rows


@app.route("/csv/import/<token>", method=["GET", "POST"])
@login_required("csv.import")
def csv_mapping(token):
    meta, rows = _load_tmp(token)
    target = meta["target"]
    if target != "monthly" and not has_cap(current_user(), "referral.edit"):
        abort(403)
    header = [h.strip() for h in rows[0]]
    flds = fields_for(target)
    mp = CsvMapping.get_or_none(CsvMapping.id == meta.get("mapping_id")) if meta.get("mapping_id") else None
    if mp and mp.target != target:
        mp = None
    # 初期のマッピング：保存済マッピング → 見出しが項目名・キーと一致するもの
    if request.method == "POST":
        mapping = {k: form_str(f"map_{k}") for k, *_ in flds if form_str(f"map_{k}")}
        date_fmt = form_str("date_format")
        key_columns = form_str("key_columns")
        try:
            value_map = json.loads(form_str("value_map") or "{}")
        except ValueError:
            abort(400, "値の置き換えのJSONが不正です")
    elif mp:
        mapping, date_fmt, key_columns, value_map = mp.mapping_dict(), mp.date_format, mp.key_columns, mp.value_map_dict()
    else:
        mapping = {}
        for k, label, *_ in flds:
            for h in header:
                if h in (label, k):
                    mapping[k] = h
        date_fmt, key_columns, value_map = "", {"referral": "patient_no,received_date", "reverse": "patient_no,date"}.get(target, ""), {}
    action = form_str("action") if request.method == "POST" else ""
    if not isinstance(value_map, dict) or any(
        not isinstance(rule, dict) or any(not isinstance(v, str) for v in rule.values())
        for rule in value_map.values()
    ):
        abort(400, "置き換えは項目ごとに文字列の対応を指定してください")
    mapped = map_rows(rows, target, mapping, value_map, date_fmt)
    if target in ("referral", "reverse") and key_columns:
        keys = [k.strip() for k in key_columns.split(",") if k.strip()]
        for _, data, errs in mapped:
            if any(data.get(key) in ("", None) for key in keys):
                errs.append("重複判定キーが未設定です。列の対応と値を確認してください")
    errors = [(n, e) for n, d, e in mapped if e]
    if action == "save_mapping" or form_str("save_name"):
        name = form_str("save_name") or (mp.name if mp else f"{TARGET_LABELS[target]} {dt.date.today()}")
        m = mp if (mp and form_str("overwrite")) else CsvMapping(target=target)
        m.name, m.encoding, m.date_format = name, meta["encoding"], date_fmt
        m.mapping, m.value_map, m.key_columns = json.dumps(mapping, ensure_ascii=False), json.dumps(value_map, ensure_ascii=False), key_columns
        m.save()
        audit("update", "csv_mapping", m.id, name)
        flash(f"列マッピング「{name}」を保存しました")
    if action == "commit":
        if errors and not form_str("skip_errors"):
            flash(f"エラーのある行が{len(errors)}行あります。修正するか「エラー行を飛ばして取り込む」にチェックしてください。", "err")
        else:
            result = do_import(target, mapped, key_columns, meta)
            for ext in (".csv", ".json"):
                try:
                    os.remove(os.path.join(TMP_DIR, token + ext))
                except OSError:
                    pass
            audit("import", target, "", json.dumps(result, ensure_ascii=False), patient_related=target in ("referral", "reverse"))
            return render("csv_result.html", result=result, target=target, targets=TARGET_LABELS, title="取込結果")
    preview = mapped[:20]
    return render("csv_mapping.html", token=token, meta=meta, header=header, flds=flds, mapping=mapping, date_fmt=date_fmt,
                  key_columns=key_columns, value_map=json.dumps(value_map, ensure_ascii=False), preview=preview,
                  errors=errors[:50], n_errors=len(errors), total=len(mapped), targets=TARGET_LABELS, mp=mp,
                  sample=rows[1:4], title="CSV取込：列の対応づけ")


def do_import(target, mapped, key_columns, meta):
    created = updated = skipped = errors = 0
    unmatched = set()
    u = current_user()
    with db.atomic():
        for n, d, errs in mapped:
            if errs:
                errors += 1
                continue
            if target == "facility":
                f = None
                if d.get("code"):
                    f = Facility.get_or_none(Facility.code == d["code"])
                f = f or Facility.get_or_none(Facility.name == d["name"])
                if f:
                    for k, v in d.items():
                        if v not in (None, ""):
                            setattr(f, k, v)
                    f.save()
                    updated += 1
                else:
                    Facility.create(**{k: v for k, v in d.items() if v is not None})
                    created += 1
            elif target == "referral":
                ik = import_key_for(d, key_columns)
                if ik and Referral.select().where(Referral.import_key == ik).exists():
                    skipped += 1
                    continue
                d["import_key"] = ik
                if d.get("is_first_visit") is None:
                    d["is_first_visit"] = True
                r = referral_from_dict(d, u.display_name, "csv")
                if d.get("facility_name") and not r.facility_id:
                    unmatched.add(d["facility_name"])
                created += 1
            elif target == "reverse":
                ik = import_key_for(d, key_columns)
                if ik and ReverseReferral.select().where(ReverseReferral.import_key == ik).exists():
                    skipped += 1
                    continue
                fac = find_facility(d.get("facility_name"))
                if d.get("facility_name") and not fac:
                    unmatched.add(d["facility_name"])
                ReverseReferral.create(
                    date=d["date"], patient=get_or_create_patient(d.get("patient_no"), d.get("patient_name", "")),
                    department=find_department(d.get("department")), physician=find_physician(d.get("physician")),
                    facility=fac, facility_doctor=d.get("facility_doctor", "") or "", reason=d.get("reason", "") or "",
                    letter_sent_date=d.get("letter_sent_date"), report_received_date=d.get("report_received_date"),
                    report_status="received" if d.get("report_received_date") else "waiting",
                    note=(d.get("note") or "") + ("" if fac or not d.get("facility_name") else f"\n[取込時に連携先未照合] {d.get('facility_name')}"),
                    source="csv", import_key=ik, created_by=u.display_name)
                created += 1
            elif target == "monthly":
                for k, v in d.items():
                    if k == "ym" or v is None:
                        continue
                    MonthlyFigure.insert(ym=d["ym"], variable=k, value=v).on_conflict(
                        conflict_target=[MonthlyFigure.ym, MonthlyFigure.variable], update={MonthlyFigure.value: v}).execute()
                    updated += 1
    return {"created": created, "updated": updated, "skipped": skipped, "errors": errors,
            "unmatched": sorted(unmatched), "filename": meta.get("filename")}


@app.post("/csv/mappings/<mid:int>/delete")
@login_required("csv.import")
def mapping_delete(mid):
    m = CsvMapping.get_or_none(CsvMapping.id == mid) or abort(404)
    if m.target != "monthly" and not has_cap(current_user(), "referral.edit"):
        abort(403)
    audit("delete", "csv_mapping", m.id, m.name)
    m.delete_instance()
    flash("マッピングを削除しました")
    redirect("/csv")


# ------------------------------------------------------------------ 出力
def csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@", "＝", "＋", "－", "＠")):
        return "'" + value
    if isinstance(value, dt.date):
        return value.strftime("%Y/%m/%d")
    return value


def csv_response(filename, header, rows, encoding=None):
    enc = encoding or (query_str("enc") or "cp932")
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(map(csv_cell, header))
    for r in rows:
        w.writerow(map(csv_cell, r))
    data = buf.getvalue()
    if enc == "utf-8":
        body = ("﻿" + data).encode("utf-8")
    else:
        body = data.encode("cp932", errors="replace")
    from urllib.parse import quote
    response.content_type = "text/csv; charset=" + ("utf-8" if enc == "utf-8" else "Shift_JIS")
    response.set_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(filename)}")
    return body


def _yn(b):
    return "1" if b else "0"


@app.route("/csv/export/<kind>")
@login_required(any_caps=["csv.export", "admin"])
def csv_export(kind):
    u = current_user()
    today = dt.date.today().strftime("%Y%m%d")
    pview = has_cap(u, "patient.view")
    dfrom, dto = parse_date(query_str("from")), parse_date(query_str("to"))
    if kind == "facilities":
        hdr = [l for _, l, _, _ in FIELDS["facility"]] + ["状態", "ID"]
        rows = [[getattr(f, k) if t != "bool" else _yn(getattr(f, k)) for k, _, t, _ in FIELDS["facility"]] + [f.status_label, f.id]
                for f in Facility.select().order_by(Facility.kana)]
        audit("export", "facility", "", f"{len(rows)}件")
        return csv_response(f"連携先台帳_{today}.csv", hdr, rows)
    if kind == "referrals":
        q = Referral.select()
        if dfrom:
            q = q.where(Referral.received_date >= dfrom)
        if dto:
            q = q.where(Referral.received_date <= dto)
        hdr = [l for _, l, _, _ in FIELDS["referral"]] + ["ID", "返書状況"]
        rows = []
        for r in q.order_by(Referral.received_date):
            p = r.patient
            reps = "／".join(f"{x.stage.name}:{x.status_label}" for x in r.replies)
            rows.append([r.received_date, r.route, r.facility.name if r.facility else "", r.facility_doctor,
                         p.patient_no if p and pview else "", p.name if p and pview else "", p.kana if p and pview else "",
                         p.sex if p and pview else "", p.birthdate if p and pview else None,
                         r.department.name if r.department else "", r.physician.name if r.physician else "", r.purpose,
                         r.appointment_date, r.visit_date, r.status_label, _yn(r.is_first_visit), _yn(r.is_emergency),
                         r.note, r.id, reps])
        audit("export", "referral", "", f"{len(rows)}件 患者情報{'あり' if pview else 'なし'}", patient_related=pview)
        return csv_response(f"紹介_{today}.csv", hdr, rows)
    if kind == "reverses":
        q = ReverseReferral.select()
        if dfrom:
            q = q.where(ReverseReferral.date >= dfrom)
        if dto:
            q = q.where(ReverseReferral.date <= dto)
        hdr = [l for _, l, _, _ in FIELDS["reverse"]] + ["受診報告", "ID"]
        rows = []
        for v in q.order_by(ReverseReferral.date):
            p = v.patient
            rows.append([v.date, p.patient_no if p and pview else "", p.name if p and pview else "",
                         v.department.name if v.department else "", v.physician.name if v.physician else "",
                         v.facility.name if v.facility else "", v.facility_doctor, v.reason, v.letter_sent_date,
                         v.report_received_date, v.note, v.report_label, v.id])
        audit("export", "reverse", "", f"{len(rows)}件", patient_related=pview)
        return csv_response(f"逆紹介_{today}.csv", hdr, rows)
    if kind == "replies":
        hdr = ["返書ID", "紹介ID", "段階", "担当医", "期限", "状態", "作成日", "送付日", "送付方法", "督促回数", "紹介元", "受診日"]
        rows = [[x.id, x.referral_id, x.stage.name, x.physician.name if x.physician else "", x.due_date, x.status_label,
                 x.written_date, x.sent_date, x.sent_method, x.remind_count,
                 x.referral.facility.name if x.referral.facility else "", x.referral.visit_date]
                for x in ReplyLetter.select().order_by(ReplyLetter.due_date)]
        audit("export", "reply", "", f"{len(rows)}件")
        return csv_response(f"返書_{today}.csv", hdr, rows)
    if kind == "monthly":
        from .stats import period_table
        from .routes_stats import _fy
        fy = _fy()
        months = fiscal_months(fy)
        defs, trows = period_table(months)
        variables = list(StatVariable.select().order_by(StatVariable.sort))
        hdr = ["年月"] + [v.label for v in variables] + [d.name for d in defs]
        rows = [[r["ym"]] + [r["vars"].get(v.key) for v in variables] + [x["value"] for x in r["rates"]] for r in trows]
        audit("export", "monthly", fy, "")
        return csv_response(f"月次集計_{fy}年度.csv", hdr, rows)
    if kind == "ranking":
        from .stats import referral_counts_by, reverse_counts_by
        axis = query_str("axis", "facility")
        dfrom = dfrom or add_months(dt.date.today().replace(day=1), -11)
        dto = dto or dt.date.today()
        ref = dict(referral_counts_by(axis, dfrom, dto))
        rev = dict(reverse_counts_by(axis if axis != "kind" else "facility", dfrom, dto))
        keys = sorted(set(ref) | set(rev), key=lambda k: -ref.get(k, 0))
        audit("export", "ranking", axis, f"{dfrom}〜{dto}")
        return csv_response(f"ランキング_{axis}_{today}.csv", ["区分", "紹介", "逆紹介"], [[k, ref.get(k, 0), rev.get(k, 0)] for k in keys])
    if kind == "addresses":
        from .routes_support import _label_rows
        rows = [[f.postal, f.address, f.name, to, f.phone, f.fax, f.kind, f.area] for f, to in _label_rows(request.query)]
        audit("export", "addresses", query_str("event"), f"{len(rows)}件")
        return csv_response(f"住所録_{today}.csv", ["郵便番号", "住所", "施設名", "宛名", "電話", "FAX", "種別", "地域"], rows)
    if kind == "contacts":
        rows = [[c.date, c.facility.name, c.kind, c.staff, c.attendees, c.summary, c.next_action, c.next_date]
                for c in ContactLog.select().order_by(ContactLog.date)]
        audit("export", "contact", "", f"{len(rows)}件")
        return csv_response(f"訪問記録_{today}.csv", ["日付", "連携先", "種別", "担当", "先方", "内容", "次のアクション", "次回予定"], rows)
    if kind == "audit":
        if not has_cap(u, "admin"):
            abort(403)
        q = AuditLog.select().order_by(AuditLog.ts)
        if dfrom:
            q = q.where(AuditLog.ts >= dt.datetime.combine(dfrom, dt.time()))
        if dto:
            q = q.where(AuditLog.ts < dt.datetime.combine(dto + dt.timedelta(days=1), dt.time()))
        rows = [[a.ts.strftime("%Y/%m/%d %H:%M:%S"), a.username, a.action, a.target, a.target_id, a.detail, a.ip, _yn(a.patient_related)] for a in q]
        audit("export", "audit", "", f"{len(rows)}件")
        return csv_response(f"監査ログ_{today}.csv", ["日時", "ユーザー", "操作", "対象", "対象ID", "内容", "IP", "患者関連"], rows)
    abort(404)
