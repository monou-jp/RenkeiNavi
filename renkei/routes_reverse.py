"""逆紹介（後方連携）と退院前連絡"""
import datetime as dt

from bottle import request, redirect, abort

from .core import (app, checked_id, local_path, render, current_user, login_required, audit, flash, form_str, form_int, form_date,
                   query_str, paginate, has_cap, parse_date)
from .models import db, ReverseReferral, DischargeContact, Referral, Facility, Patient
from .services import choices, departments, physicians, get_or_create_patient, find_facility


def _resolve_facility():
    fid = form_int("facility_id")
    fac = Facility.get_or_none(Facility.id == fid) if fid else None
    if not fac and form_str("facility_id_label"):
        fac = find_facility(form_str("facility_id_label"))
    return fac


# ================================================================== 逆紹介
@app.route("/reverses")
@login_required("referral.view")
def reverse_list():
    RR = ReverseReferral
    q = RR.select()
    kw = query_str("q")
    if kw:
        fids = Facility.select(Facility.id).where(Facility.name.contains(kw) | Facility.kana.contains(kw))
        if has_cap(current_user(), "patient.view"):
            pids = Patient.select(Patient.id).where(Patient.patient_no.contains(kw) | Patient.name.contains(kw) | Patient.kana.contains(kw))
            q = q.where(RR.facility.in_(fids) | RR.patient.in_(pids))
        else:
            q = q.where(RR.facility.in_(fids))
    if query_str("report"):
        q = q.where(RR.report_status == query_str("report"))
    if query_str("letter") == "unsent":
        q = q.where(RR.letter_sent_date.is_null())
    if query_str("dept"):
        q = q.where(RR.department == checked_id(query_str("dept")))
    dfrom, dto = parse_date(query_str("from")), parse_date(query_str("to"))
    if dfrom:
        q = q.where(RR.date >= dfrom)
    if dto:
        q = q.where(RR.date <= dto)
    items, p = paginate(q.order_by(RR.date.desc(), RR.id.desc()))
    if has_cap(current_user(), "patient.view") and items:
        audit("view_list", "reverse", "", f"query={request.query_string} 件数={len(items)}", patient_related=True)
    return render("reverses.html", items=items, p=p, depts=departments(), title="逆紹介（後方連携）")


def _rev_ctx(v):
    return dict(v=v, depts=departments(), phys=physicians(), reasons=choices("reverse_reason"),
                methods=choices("send_method"), reports=list(ReverseReferral.REPORT_LABELS.items()))


@db.atomic("IMMEDIATE")
def _save_reverse(v):
    if not form_str("patient_no"):
        abort(400, "カルテIDは必須です")
    is_new = v.id is None
    v.date = form_date("date") or dt.date.today()
    v.patient = get_or_create_patient(form_str("patient_no"), form_str("patient_name"), form_str("patient_kana"))
    v.department = form_int("department")
    v.physician = form_int("physician")
    v.facility = _resolve_facility()
    v.facility_doctor = form_str("facility_doctor")
    v.reason = form_str("reason")
    v.letter_sent_date = form_date("letter_sent_date")
    v.letter_method = form_str("letter_method")
    v.report_status = form_str("report_status") or "waiting"
    v.report_received_date = form_date("report_received_date")
    if v.report_received_date and v.report_status == "waiting":
        v.report_status = "received"
    v.origin_referral = form_int("origin_referral")
    if v.origin_referral_id:
        origin = Referral.get_or_none(Referral.id == v.origin_referral_id)
        if not origin or origin.patient_id != v.patient_id:
            abort(400, "元の紹介とカルテIDが一致しません")
    if v.report_status not in ReverseReferral.REPORT_LABELS:
        abort(400, "受診報告の状態が不正です")
    if v.report_status == "received" and not v.report_received_date:
        abort(400, "受診報告受領日を入力してください")
    if v.report_status == "not_needed":
        v.report_received_date = None
    v.note = form_str("note")
    if is_new:
        v.created_by = current_user().display_name
    v.save()
    audit("create" if is_new else "update", "reverse", v.id, f"逆紹介先={v.facility.name if v.facility else ''}", patient_related=True)
    return v


@app.route("/reverses/new", method=["GET", "POST"])
@login_required("referral.edit")
def reverse_new():
    if request.method == "POST":
        v = _save_reverse(ReverseReferral())
        flash("逆紹介を登録しました" + ("" if v.facility else "（逆紹介先が台帳にないため未紐づけです）"), "ok" if v.facility else "warn")
        redirect(f"/reverses/{v.id}")
    v = ReverseReferral(date=dt.date.today(), report_status="waiting")
    rq = request.query.get("referral", "")
    if rq.isdigit():
        ref = Referral.get_or_none(Referral.id == checked_id(rq))
        if ref:
            # 紹介元へ戻す逆紹介を想定して初期値を入れる
            v.origin_referral = ref
            v.patient, v.facility, v.facility_doctor = ref.patient, ref.facility, ref.facility_doctor
            v.department, v.physician = ref.department, ref.physician
    return render("reverse_form.html", **_rev_ctx(v), title="逆紹介を登録")


@app.route("/reverses/<vid:int>")
@login_required("referral.view")
def reverse_detail(vid):
    v = ReverseReferral.get_or_none(ReverseReferral.id == vid) or abort(404)
    if has_cap(current_user(), "patient.view"):
        audit("view", "reverse", v.id, "", patient_related=True)
    return render("reverse_detail.html", v=v, methods=choices("send_method"), title="逆紹介の詳細")


@app.route("/reverses/<vid:int>/edit", method=["GET", "POST"])
@login_required("referral.edit")
def reverse_edit(vid):
    v = ReverseReferral.get_or_none(ReverseReferral.id == vid) or abort(404)
    if request.method == "POST":
        _save_reverse(v)
        flash("保存しました")
        redirect(f"/reverses/{v.id}")
    return render("reverse_form.html", **_rev_ctx(v), title="逆紹介の編集")


@app.post("/reverses/<vid:int>/quick")
@login_required("referral.edit")
def reverse_quick(vid):
    v = ReverseReferral.get_or_none(ReverseReferral.id == vid) or abort(404)
    action = form_str("action")
    if action == "letter":
        v.letter_sent_date = form_date("date") or dt.date.today()
        v.letter_method = form_str("method")
        msg = "紹介状の送付を記録しました"
    elif action == "report":
        v.report_status = "received"
        v.report_received_date = form_date("date") or dt.date.today()
        msg = "受診報告の受領を記録しました"
    elif action == "not_needed":
        v.report_status = "not_needed"
        v.report_received_date = None
        msg = "受診報告を不要にしました"
    else:
        abort(400)
    v.save()
    audit("update", "reverse", v.id, msg, patient_related=True)
    flash(msg)
    redirect(local_path(request.forms.get("back")) or f"/reverses/{v.id}")


@app.post("/reverses/<vid:int>/delete")
@login_required("referral.edit")
def reverse_delete(vid):
    v = ReverseReferral.get_or_none(ReverseReferral.id == vid) or abort(404)
    audit("delete", "reverse", v.id, f"日付={v.date}", patient_related=True)
    v.delete_instance()
    flash("削除しました")
    redirect("/reverses")


# ================================================================== 退院前連絡
@app.route("/discharge")
@login_required("referral.view")
def discharge_list():
    q = DischargeContact.select()
    kw = query_str("q")
    if kw:
        fids = Facility.select(Facility.id).where(Facility.name.contains(kw))
        cond = DischargeContact.facility.in_(fids) | DischargeContact.contact_person.contains(kw)
        if has_cap(current_user(), "patient.view"):
            pids = Patient.select(Patient.id).where(Patient.patient_no.contains(kw) | Patient.name.contains(kw))
            cond = cond | DischargeContact.patient.in_(pids)
        q = q.where(cond)
    if query_str("upcoming"):
        q = q.where(DischargeContact.planned_discharge >= dt.date.today())
    items, p = paginate(q.order_by(DischargeContact.date.desc(), DischargeContact.id.desc()))
    if has_cap(current_user(), "patient.view") and items:
        audit("view_list", "discharge", "", f"件数={len(items)}", patient_related=True)
    return render("discharge.html", items=items, p=p, kinds=choices("discharge_kind"), title="退院前連絡")


@app.route("/discharge/new", method=["GET", "POST"])
@app.route("/discharge/<did:int>", method=["GET", "POST"])
@login_required("referral.view")
def discharge_form(did=None):
    c = DischargeContact.get_or_none(DischargeContact.id == did) if did else DischargeContact(date=dt.date.today(), staff=current_user().display_name)
    if c is None:
        abort(404)
    if request.method == "POST":
        if not has_cap(current_user(), "referral.edit"):
            abort(403)
        if form_str("action") == "delete" and c.id:
            audit("delete", "discharge", c.id, "", patient_related=True)
            c.delete_instance()
            flash("削除しました")
            redirect("/discharge")
        is_new = c.id is None
        c.date = form_date("date") or dt.date.today()
        c.patient = get_or_create_patient(form_str("patient_no"), form_str("patient_name"))
        c.facility = _resolve_facility()
        c.contact_person = form_str("contact_person")
        c.kind = form_str("kind")
        c.ward = form_str("ward")
        c.planned_discharge = form_date("planned_discharge")
        c.summary = form_str("summary")
        c.next_action = form_str("next_action")
        c.staff = form_str("staff")
        c.save()
        audit("create" if is_new else "update", "discharge", c.id, "", patient_related=True)
        flash("保存しました")
        redirect("/discharge")
    if c.id and has_cap(current_user(), "patient.view"):
        audit("view", "discharge", c.id, "", patient_related=True)
    return render("discharge_form.html", c=c, kinds=choices("discharge_kind"), title="退院前連絡の記録")
