"""紹介（前方連携）と返書管理"""
import datetime as dt

from bottle import request, redirect, abort

from .core import (app, checked_id, local_path, render, current_user, login_required, audit, flash, form_str, form_int, form_bool, form_date,
                   query_str, paginate, get_int, has_cap, parse_date, now)
from .models import (Referral, ReplyLetter, ReplyStage, Physician, Department, Facility, ReminderLog, db)
from .services import (choices, departments, physicians, get_or_create_patient, find_facility, ensure_auto_replies,
                       open_replies_query, remind, due_for)


def _log_list(target, items, field="patient"):
    """患者名が見える一覧は「誰がどの一覧を開いたか」を記録する"""
    u = current_user()
    if has_cap(u, "patient.view") and items:
        ids = ",".join(str(getattr(i, "id")) for i in items[:200])
        audit("view_list", target, "", f"query={request.query_string} ids={ids}", patient_related=True)


# ================================================================== 紹介一覧
@app.route("/referrals")
@login_required("referral.view")
def referral_list():
    R = Referral
    q = R.select()
    kw = query_str("q")
    status = query_str("status")
    dept = query_str("dept")
    dfrom, dto = parse_date(query_str("from")), parse_date(query_str("to"))
    f = query_str("f")
    if kw:
        from .models import Patient
        pids = Patient.select(Patient.id).where(Patient.patient_no.contains(kw) | Patient.name.contains(kw) | Patient.kana.contains(kw))
        fids = Facility.select(Facility.id).where(Facility.name.contains(kw) | Facility.kana.contains(kw))
        if has_cap(current_user(), "patient.view"):
            q = q.where(R.patient.in_(pids) | R.facility.in_(fids) | R.facility_doctor.contains(kw))
        else:
            q = q.where(R.facility.in_(fids) | R.facility_doctor.contains(kw))
    if status:
        q = q.where(R.status == status)
    if dept:
        q = q.where(R.department == checked_id(dept))
    if dfrom:
        q = q.where(R.received_date >= dfrom)
    if dto:
        q = q.where(R.received_date <= dto)
    if f == "unconfirmed":
        q = q.where((R.appointment_date < dt.date.today()) & (R.status == "booked"))
    if f == "today":
        q = q.where(R.appointment_date == dt.date.today())
    q = q.order_by(R.received_date.desc(), R.id.desc())
    items, p = paginate(q)
    _log_list("referral", items)
    return render("referrals.html", items=items, p=p, depts=departments(), title="紹介（前方連携）",
                  statuses=list(Referral.STATUS_LABELS.items()))


def _referral_ctx(r=None):
    return dict(r=r, depts=departments(), phys=physicians(), routes=choices("referral_route"),
                purposes=choices("referral_purpose"), noshow=choices("no_show_reason"),
                statuses=list(Referral.STATUS_LABELS.items()))


@db.atomic("IMMEDIATE")
def _save_referral(r):
    u = current_user()
    fac = None
    fid = form_int("facility_id")
    if fid:
        fac = Facility.get_or_none(Facility.id == fid)
    if not fac and form_str("facility_id_label"):
        fac = find_facility(form_str("facility_id_label"))
    if not form_str("patient_no") or form_str("status", "booked") not in Referral.STATUS_LABELS:
        abort(400, "カルテIDと紹介状態を確認してください")
    patient = get_or_create_patient(form_str("patient_no"), form_str("patient_name"), form_str("patient_kana"),
                                    form_str("sex"), form_date("birthdate"))
    is_new = r is None
    if is_new:
        r = Referral(created_by=u.display_name)
    before = dict(r.__data__) if not is_new else {}
    r.received_date = form_date("received_date") or dt.date.today()
    r.route = form_str("route")
    r.facility = fac
    r.facility_doctor = form_str("facility_doctor")
    r.patient = patient
    r.department = form_int("department")
    r.physician = form_int("physician")
    r.purpose = form_str("purpose")
    r.appointment_date = form_date("appointment_date")
    r.appointment_time = form_str("appointment_time")
    r.fax_confirm_sent = form_date("fax_confirm_sent")
    r.status = form_str("status") or "booked"
    r.visit_date = form_date("visit_date")
    if r.status == "visited" and not r.visit_date:
        r.visit_date = r.appointment_date or dt.date.today()
    r.is_first_visit = form_bool("is_first_visit")
    r.is_emergency = form_bool("is_emergency")
    r.admitted = form_bool("admitted")
    r.discharge_date = form_date("discharge_date")
    r.no_show_reason = form_str("no_show_reason")
    r.no_show_followup = form_str("no_show_followup")
    r.note = form_str("note")
    r.updated_at = now()
    with db.atomic():
        r.save()
        created = ensure_auto_replies(r)
    if is_new:
        audit("create", "referral", r.id, f"紹介元={fac.name if fac else ''}", patient_related=True)
    else:
        changed = [k for k, v in r.__data__.items() if before.get(k) != v and k != "updated_at"]
        audit("update", "referral", r.id, "変更項目=" + ",".join(changed), patient_related=True)
    return r, created, fac


@app.route("/referrals/new", method=["GET", "POST"])
@login_required("referral.edit")
def referral_new():
    if request.method == "POST":
        if not form_str("patient_no"):
            flash("カルテIDは必須です（電子カルテ未登録の場合は仮IDを入力し、後で修正してください）", "err")
            redirect("/referrals/new")
        r, created, fac = _save_referral(None)
        msg = "紹介を登録しました"
        if created:
            msg += f"（返書予定 {len(created)} 件を作成）"
        if not fac and form_str("facility_id_label"):
            msg += "。紹介元が台帳にないため未紐づけです。台帳に登録してから編集で紐づけてください"
        flash(msg, "ok" if fac or not form_str("facility_id_label") else "warn")
        redirect(f"/referrals/{r.id}")
    today = dt.date.today()
    fq = request.query.get("facility", "")
    fac = Facility.get_or_none(Facility.id == checked_id(fq)) if fq.isdigit() else None
    r = Referral(received_date=today, route="FAX予約", status="booked", is_first_visit=True, facility=fac)
    return render("referral_form.html", **_referral_ctx(r), title="紹介を受付", is_new=True)


@app.route("/referrals/<rid:int>")
@login_required("referral.view")
def referral_detail(rid):
    r = Referral.get_or_none(Referral.id == rid) or abort(404)
    if has_cap(current_user(), "patient.view"):
        audit("view", "referral", r.id, f"patient_no={r.patient.patient_no if r.patient else ''}", patient_related=True)
    stages = list(ReplyStage.select().where(ReplyStage.active == True).order_by(ReplyStage.sort))  # noqa
    from .models import ReverseReferral
    reverses = list(ReverseReferral.select().where((ReverseReferral.origin_referral == r) | ((ReverseReferral.patient == r.patient) & (ReverseReferral.patient.is_null(False)))).order_by(ReverseReferral.date.desc())) if r.patient_id else []
    others = list(Referral.select().where((Referral.patient == r.patient) & (Referral.id != r.id)).order_by(Referral.received_date.desc())) if r.patient_id else []
    return render("referral_detail.html", r=r, replies=list(r.replies.order_by(ReplyLetter.id)), stages=stages,
                  phys=physicians(), methods=choices("send_method"), noshow=choices("no_show_reason"),
                  reverses=reverses, others=others, title="紹介の詳細")


@app.route("/referrals/<rid:int>/edit", method=["GET", "POST"])
@login_required("referral.edit")
def referral_edit(rid):
    r = Referral.get_or_none(Referral.id == rid) or abort(404)
    if request.method == "POST":
        r, created, _ = _save_referral(r)
        flash("保存しました" + (f"（返書予定 {len(created)} 件を作成）" if created else ""))
        redirect(f"/referrals/{r.id}")
    audit("view", "referral", r.id, "編集画面", patient_related=True)
    return render("referral_form.html", **_referral_ctx(r), title="紹介の編集")


@app.post("/referrals/<rid:int>/status")
@login_required("referral.edit")
def referral_status(rid):
    """詳細画面からのワンクリック更新（受診済・未受診・取消）"""
    r = Referral.get_or_none(Referral.id == rid) or abort(404)
    st = form_str("status")
    if st not in Referral.STATUS_LABELS:
        abort(400)
    r.status = st
    if st == "visited":
        r.visit_date = form_date("visit_date") or r.appointment_date or dt.date.today()
        r.is_first_visit = form_bool("is_first_visit")
    if st == "no_show":
        r.no_show_reason = form_str("no_show_reason")
        r.no_show_followup = form_str("no_show_followup")
    r.updated_at = now()
    with db.atomic():
        r.save()
        created = ensure_auto_replies(r)
    audit("update", "referral", r.id, f"状態={r.status_label}", patient_related=True)
    flash(f"状態を「{r.status_label}」にしました" + (f"。返書予定 {len(created)} 件を作成しました" if created else ""))
    redirect(f"/referrals/{r.id}")


@app.post("/referrals/<rid:int>/delete")
@login_required("referral.edit")
def referral_delete(rid):
    r = Referral.get_or_none(Referral.id == rid) or abort(404)
    if r.replies.where(ReplyLetter.status == "sent").exists() and not has_cap(current_user(), "admin"):
        flash("送付済の返書がある紹介は管理者のみ削除できます。取消にしてください。", "err")
        redirect(f"/referrals/{rid}")
    audit("delete", "referral", r.id, f"受付日={r.received_date} 紹介元={r.facility.name if r.facility else ''}", patient_related=True)
    r.delete_instance(recursive=True)
    flash("削除しました")
    redirect("/referrals")


# ================================================================== 返書
@app.post("/referrals/<rid:int>/replies")
@login_required("reply.manage")
def reply_add(rid):
    r = Referral.get_or_none(Referral.id == rid) or abort(404)
    stage = ReplyStage.get_or_none(ReplyStage.id == form_int("stage")) or abort(400)
    due = form_date("due_date") or due_for(stage, r) or (dt.date.today() + dt.timedelta(days=stage.due_days))
    rl = ReplyLetter.create(referral=r, stage=stage, physician=form_int("physician") or r.physician_id, due_date=due,
                            note=form_str("note"))
    audit("create", "reply", rl.id, f"referral={r.id} 段階={stage.name} 期限={due}", patient_related=True)
    flash(f"{stage.name}の返書予定を追加しました（期限 {due:%Y/%m/%d}）")
    redirect(f"/referrals/{rid}")


@app.post("/replies/<rid:int>")
@login_required(any_caps=["reply.manage", "reply.own"])
def reply_update(rid):
    rl = ReplyLetter.get_or_none(ReplyLetter.id == rid) or abort(404)
    u = current_user()
    manage = has_cap(u, "reply.manage")
    action = form_str("action")
    if not manage:
        # 医師は自分の返書の「作成済」だけ登録できる
        if not (rl.physician and rl.physician.active and rl.physician.user_id == u.id):
            abort(403)
        if action != "written":
            abort(403)
        with db.atomic("IMMEDIATE"):
            updated = (ReplyLetter.update(status="written", written_date=dt.date.today())
                       .where((ReplyLetter.id == rid) & (ReplyLetter.status == "pending") &
                              ReplyLetter.physician.in_(Physician.select(Physician.id).where(Physician.user == u, Physician.active == True)))
                       .execute())
            if not updated:
                abort(409, "担当医または状態が変わりました。再読み込みしてください")
            audit("update", "reply", rl.id, "医師が作成済に更新", patient_related=True)
        flash("作成済にしました。連携室が送付します。")
        redirect(local_path(request.forms.get("back")) or "/my/replies")
    allowed = {"pending": {"written", "sent", "not_needed"}, "written": {"sent", "not_needed"},
               "sent": {"reopen"}, "not_needed": {"reopen"}}
    if action != "edit" and action not in allowed.get(rl.status, set()):
        abort(409, "現在の返書の状態ではこの操作はできません")
    if rl.status == "sent" and action == "reopen" and not has_cap(u, "admin"):
        abort(403, "送付済の取消は管理者のみ可能です")
    previous = rl.status
    today = dt.date.today()
    if action == "written":
        rl.status, rl.written_date = "written", form_date("written_date") or today
    elif action == "sent":
        rl.status = "sent"
        rl.written_date = rl.written_date or form_date("sent_date") or today
        rl.sent_date = form_date("sent_date") or today
        rl.sent_method = form_str("sent_method") or rl.sent_method
        rl.sent_by = u.display_name
    elif action == "not_needed":
        rl.status = "not_needed"
        rl.note = (rl.note + "\n" if rl.note else "") + "不要理由：" + form_str("reason")
    elif action == "reopen":
        rl.status, rl.written_date, rl.sent_date = "pending", None, None
        rl.sent_method, rl.sent_by = "", ""
    elif action == "edit":
        rl.due_date = form_date("due_date") or rl.due_date
        rl.physician = form_int("physician") or None
        rl.note = form_str("note")
    with db.atomic("IMMEDIATE"):
        if ReplyLetter.get_or_none(ReplyLetter.id == rid, ReplyLetter.status == previous) is None:
            abort(409, "返書の状態が変わりました。再読み込みしてください")
        rl.save(only=rl.dirty_fields)
        audit("update", "reply", rl.id, f"action={action} 状態={rl.status_label}", patient_related=True)
    flash(f"返書（{rl.stage.name}）を更新しました：{rl.status_label}")
    redirect(local_path(request.forms.get("back")) or f"/referrals/{rl.referral_id}")


@app.post("/replies/<rid:int>/delete")
@login_required("reply.manage")
def reply_delete(rid):
    rl = ReplyLetter.get_or_none(ReplyLetter.id == rid) or abort(404)
    if rl.status == "sent" and not has_cap(current_user(), "admin"):
        abort(403)
    ref = rl.referral_id
    audit("delete", "reply", rl.id, f"referral={ref} 段階={rl.stage.name}", patient_related=True)
    rl.delete_instance(recursive=True)
    flash("返書予定を削除しました")
    redirect(f"/referrals/{ref}")


def _reply_query():
    today = dt.date.today()
    soon = today + dt.timedelta(days=get_int("due_soon_days", 3))
    RL = ReplyLetter
    f = query_str("f", "open")
    q = RL.select(RL, Referral).join(Referral)
    if f == "overdue":
        q = q.where(RL.status.in_(["pending", "written"]) & (RL.due_date < today))
    elif f == "soon":
        q = q.where(RL.status.in_(["pending", "written"]) & RL.due_date.between(today, soon))
    elif f == "written":
        q = q.where(RL.status == "written")
    elif f == "pending":
        q = q.where(RL.status == "pending")
    elif f == "sent":
        q = q.where(RL.status == "sent")
    elif f == "open":
        q = q.where(RL.status.in_(["pending", "written"]))
    if query_str("physician"):
        pid = query_str("physician")
        q = q.where(RL.physician.is_null(True)) if pid == "none" else q.where(RL.physician == checked_id(pid))
    if query_str("dept"):
        q = q.where(Referral.department == checked_id(query_str("dept")))
    if query_str("stage"):
        q = q.where(RL.stage == checked_id(query_str("stage")))
    if f == "sent":
        return q.order_by(RL.sent_date.desc()), f
    return q.order_by(RL.due_date.asc(nulls="LAST"), RL.id), f


@app.route("/replies")
@login_required("referral.view")
def reply_list():
    q, f = _reply_query()
    items, p = paginate(q, 100)
    _log_list("reply", items)
    stages = list(ReplyStage.select().order_by(ReplyStage.sort))
    # 医師ごとの未完了件数（督促の優先度づけ）
    today = dt.date.today()
    summary = {}
    for rl in open_replies_query():
        key = rl.physician.name if rl.physician else "（担当医未設定）"
        s = summary.setdefault(key, {"open": 0, "overdue": 0, "pid": rl.physician_id or "none"})
        s["open"] += 1
        if rl.due_date and rl.due_date < today:
            s["overdue"] += 1
    summary = sorted(summary.items(), key=lambda kv: (-kv[1]["overdue"], -kv[1]["open"]))
    return render("replies.html", items=items, p=p, f=f, stages=stages, phys=physicians(), depts=departments(),
                  methods=choices("send_method"), summary=summary, title="返書管理")


@app.post("/replies/bulk")
@login_required("reply.manage")
def reply_bulk():
    ids = [checked_id(i) for i in request.forms.getall("ids") if i.isdigit()]
    action = form_str("action")
    back = local_path(request.forms.get("back")) or "/replies"
    if not ids:
        flash("対象を選択してください", "err")
        redirect(back)
    if action not in {"remind", "sent", "written"}:
        abort(400)
    rows = list(open_replies_query().where(ReplyLetter.id.in_(ids)))
    if action == "written":
        rows = [r for r in rows if r.status == "pending"]
    ids = [r.id for r in rows]
    if not rows:
        abort(409, "更新できる返書がありません")
    u = current_user()
    if action == "remind":
        n = remind(rows, u, "院内通知", form_str("message"))
        audit("remind", "reply", ",".join(map(str, ids)), f"院内通知 医師{n}名", patient_related=False)
        flash(f"{len(rows)}件を督促しました（院内通知を送った医師：{n}名。アカウント未紐づけの医師は印刷した督促一覧でお渡しください）")
    elif action == "sent":
        d = form_date("sent_date") or dt.date.today()
        with db.atomic():
            for rl in rows:
                if rl.status in ("pending", "written"):
                    rl.status, rl.sent_date, rl.sent_method, rl.sent_by = "sent", d, form_str("sent_method"), u.display_name
                    rl.written_date = rl.written_date or d
                    rl.save()
        audit("update", "reply", ",".join(map(str, ids)), f"一括送付済 {d}", patient_related=True)
        flash(f"{len(rows)}件を送付済にしました")
    elif action == "written":
        with db.atomic():
            for rl in rows:
                if rl.status == "pending":
                    rl.status, rl.written_date = "written", dt.date.today()
                    rl.save()
        audit("update", "reply", ",".join(map(str, ids)), "一括作成済", patient_related=True)
        flash(f"{len(rows)}件を作成済にしました")
    redirect(back)


@app.route("/replies/print")
@login_required("reply.manage")
def reply_print():
    """担当医ごとの督促一覧（印刷用）。手渡し・医局ポスト投函用"""
    q, f = _reply_query()
    rows = list(q)
    groups = {}
    for rl in rows:
        key = rl.physician.name if rl.physician else "（担当医未設定）"
        groups.setdefault(key, []).append(rl)
    if form_bool("log_remind") or request.query.get("log") == "1":
        remind(rows, current_user(), "督促一覧印刷")
    audit("print", "reply", "", f"督促一覧 f={f} 件数={len(rows)}", patient_related=True)
    return render("reply_print.html", groups=sorted(groups.items()), f=f, title="返書督促一覧")


@app.route("/replies/sentbook")
@login_required("reply.manage")
def reply_sentbook():
    """返書送付簿（期間内に送付した返書の記録）"""
    today = dt.date.today()
    dfrom = parse_date(query_str("from")) or today.replace(day=1)
    dto = parse_date(query_str("to")) or today
    rows = list(ReplyLetter.select().where((ReplyLetter.status == "sent") & ReplyLetter.sent_date.between(dfrom, dto)).order_by(ReplyLetter.sent_date, ReplyLetter.id))
    audit("print", "reply", "", f"返書送付簿 {dfrom}〜{dto} 件数={len(rows)}", patient_related=True)
    return render("reply_sentbook.html", rows=rows, dfrom=dfrom, dto=dto, title="返書送付簿")


@app.route("/my/replies")
@login_required("reply.own")
def my_replies():
    u = current_user()
    phs = list(Physician.select().where(Physician.user == u, Physician.active == True))
    show = query_str("show", "open")
    items, p = [], None
    if phs:
        q = ReplyLetter.select().where(ReplyLetter.physician.in_(phs))
        if show == "open":
            q = q.where(ReplyLetter.status == "pending")
        q = q.order_by(ReplyLetter.due_date.asc(nulls="LAST"))
        items, p = paginate(q)
        if items:
            audit("view_list", "reply", "", f"わたしの返書 件数={len(items)}", patient_related=True)
    return render("my_replies.html", items=items, p=p, phs=phs, show=show, title="わたしの返書")
