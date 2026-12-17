"""連携先台帳・訪問記録"""
import datetime as dt

from bottle import request, redirect, abort

from .core import (app, local_path, render, current_user, login_required, audit, flash, form_str, form_int, form_bool, form_date,
                   query_str, paginate, add_months, now, has_cap)
from .models import (Facility, FacilityDoctor, FacilityHistory, ContactLog, Referral, ReverseReferral, db)
from .services import choices, find_facility
from .stats import facility_monthly, svg_chart

TRACKED = {"name": "名称", "address": "所在地", "representative": "院長・管理者", "phone": "電話", "fax": "FAX",
           "kind": "種別", "is_registered": "連携登録"}


@app.route("/facilities")
@login_required("facility.view")
def facility_list():
    F = Facility
    q = F.select()
    kw = query_str("q")
    if kw:
        q = q.where(F.name.contains(kw) | F.kana.contains(kw) | F.address.contains(kw) | (F.code == kw) | F.representative.contains(kw))
    if query_str("kind"):
        q = q.where(F.kind == query_str("kind"))
    if query_str("area"):
        q = q.where(F.area == query_str("area"))
    st = query_str("status", "active")
    if st != "all":
        q = q.where(F.status == st)
    if query_str("registered"):
        q = q.where(F.is_registered == True)  # noqa
    items, p = paginate(q.order_by(F.kana, F.name))
    # 直近12か月の紹介・逆紹介件数を一覧に添える
    since = add_months(dt.date.today(), -12)
    ids = [f.id for f in items]
    ref_c, rev_c = {}, {}
    if ids:
        from peewee import fn
        for r in (Referral.select(Referral.facility, fn.COUNT(Referral.id).alias("c")).where(Referral.facility.in_(ids) & (Referral.received_date >= since) & (Referral.status != "cancelled")).group_by(Referral.facility)):
            ref_c[r.facility_id] = r.c
        for r in (ReverseReferral.select(ReverseReferral.facility, fn.COUNT(ReverseReferral.id).alias("c")).where(ReverseReferral.facility.in_(ids) & (ReverseReferral.date >= since)).group_by(ReverseReferral.facility)):
            rev_c[r.facility_id] = r.c
    areas = [a.area for a in Facility.select(Facility.area).distinct().where(Facility.area != "").order_by(Facility.area)]
    return render("facilities.html", items=items, p=p, kinds=choices("facility_kind"), areas=areas, st=st,
                  ref_c=ref_c, rev_c=rev_c, title="連携先台帳")


def _fac_ctx(f):
    areas = [a.area for a in Facility.select(Facility.area).distinct().where(Facility.area != "").order_by(Facility.area)]
    return dict(f=f, kinds=choices("facility_kind"), areas=areas)


@app.route("/facilities/new", method=["GET", "POST"])
@app.route("/facilities/<fid:int>/edit", method=["GET", "POST"])
@login_required("facility.edit")
def facility_form(fid=None):
    f = Facility.get_or_none(Facility.id == fid) if fid else Facility(kind="診療所", status="active", send_dm=True)
    if f is None:
        abort(404)
    if request.method == "POST":
        name = form_str("name")
        if not name:
            flash("名称は必須です", "err")
            redirect(request.path)
        if not f.id:
            dup = find_facility(name)
            if dup and not form_bool("allow_dup"):
                flash(f"同じ名称の連携先「{dup.name}」が既にあります。別の施設として登録する場合は「同名で登録する」にチェックしてください。", "warn")
                return render("facility_form.html", **_fac_ctx(Facility(name=name)), title="連携先を登録", dup=dup)
        before = {k: getattr(f, k) for k in TRACKED} if f.id else None
        f.name = name
        f.kana = form_str("kana")
        f.code = form_str("code")
        f.kind = form_str("kind")
        f.postal = form_str("postal")
        f.address = form_str("address")
        f.area = form_str("area")
        f.phone = form_str("phone")
        f.fax = form_str("fax")
        f.email = form_str("email")
        f.representative = form_str("representative")
        f.departments = form_str("departments")
        f.is_registered = form_bool("is_registered")
        f.registered_date = form_date("registered_date")
        f.send_dm = form_bool("send_dm")
        f.notes = form_str("notes")
        f.updated_at = now()
        with db.atomic():
            f.save()
            if before:
                changes = []
                for k, label in TRACKED.items():
                    if before[k] != getattr(f, k):
                        def show(v):
                            return ("登録" if v else "なし") if isinstance(v, bool) else (v or "（空）")
                        changes.append(f"{label}：{show(before[k])} → {show(getattr(f, k))}")
                if changes:
                    kind = "名称変更" if before["name"] != f.name else ("移転" if before["address"] != f.address else
                           ("院長交代" if before["representative"] != f.representative else "その他"))
                    FacilityHistory.create(facility=f, date=dt.date.today(), kind=kind, description="\n".join(changes),
                                           created_by=current_user().display_name)
            else:
                FacilityHistory.create(facility=f, date=dt.date.today(), kind="その他", description="台帳に登録",
                                       created_by=current_user().display_name)
        audit("update" if fid else "create", "facility", f.id, f.name)
        flash("保存しました")
        redirect(f"/facilities/{f.id}")
    return render("facility_form.html", **_fac_ctx(f), title="連携先の編集" if fid else "連携先を登録")


@app.route("/facilities/<fid:int>")
@login_required("facility.view")
def facility_detail(fid):
    f = Facility.get_or_none(Facility.id == fid) or abort(404)
    tab = query_str("tab", "info")
    if tab == "cases" and not has_cap(current_user(), "referral.view"):
        abort(403)
    today = dt.date.today()
    months = []
    d = add_months(today.replace(day=1), -23)
    for _ in range(24):
        months.append(f"{d.year:04d}-{d.month:02d}")
        d = add_months(d, 1)
    trend = facility_monthly(f.id, months)
    chart = svg_chart([m[2:].replace("-", "/") for m in months], [("紹介", [t[1] for t in trend]), ("逆紹介", [t[2] for t in trend])], kind="bar", height=200)
    ctx = dict(f=f, tab=tab, chart=chart,
               ref_total=Referral.select().where((Referral.facility == f) & (Referral.status != "cancelled")).count(),
               rev_total=ReverseReferral.select().where(ReverseReferral.facility == f).count(),
               last_ref=Referral.select().where(Referral.facility == f).order_by(Referral.received_date.desc()).first(),
               last_contact=ContactLog.select().where(ContactLog.facility == f).order_by(ContactLog.date.desc()).first(),
               doctors=list(f.doctors.order_by(FacilityDoctor.active.desc(), FacilityDoctor.id)),
               histories=list(f.histories.order_by(FacilityHistory.date.desc(), FacilityHistory.id.desc())),
               contacts=list(f.contacts.order_by(ContactLog.date.desc()).limit(100)),
               contact_kinds=choices("contact_kind"), history_kinds=choices("history_kind"),
               title=f.name)
    if tab == "cases":
        ctx["refs"] = list(Referral.select().where(Referral.facility == f).order_by(Referral.received_date.desc()).limit(200))
        ctx["revs"] = list(ReverseReferral.select().where(ReverseReferral.facility == f).order_by(ReverseReferral.date.desc()).limit(200))
        if has_cap(current_user(), "patient.view"):
            audit("view_list", "facility_cases", f.id, f"紹介{len(ctx['refs'])}件 逆紹介{len(ctx['revs'])}件", patient_related=True)
    return render("facility_detail.html", **ctx)


@app.post("/facilities/<fid:int>/doctors")
@login_required("facility.edit")
def facility_doctor_save(fid):
    f = Facility.get_or_none(Facility.id == fid) or abort(404)
    did = form_int("doctor_id")
    u = current_user().display_name
    if did:
        d = FacilityDoctor.get_or_none((FacilityDoctor.id == did) & (FacilityDoctor.facility == f)) or abort(404)
        action = form_str("action")
        if action == "retire":
            d.active = False
            d.save()
            FacilityHistory.create(facility=f, date=form_date("date") or dt.date.today(), kind="医師交代",
                                   description=f"{d.name} 医師（{d.department}）が退職・異動", created_by=u)
            flash(f"{d.name} 医師を在籍なしにし、変更履歴に残しました")
        elif action == "toggle_reg":
            d.is_registered = not d.is_registered
            d.save()
            FacilityHistory.create(facility=f, date=dt.date.today(), kind="連携登録" if d.is_registered else "連携登録解除",
                                   description=f"{d.name} 医師", created_by=u)
            flash("連携登録医の区分を変更しました")
    else:
        name = form_str("name")
        if name:
            d = FacilityDoctor.create(facility=f, name=name, kana=form_str("kana"), department=form_str("department"),
                                      is_registered=form_bool("is_registered"), note=form_str("note"))
            FacilityHistory.create(facility=f, date=form_date("date") or dt.date.today(), kind="医師交代",
                                   description=f"{d.name} 医師（{d.department}）が着任・登録", created_by=u)
            flash("医師を追加しました")
    audit("update", "facility", f.id, "医師情報")
    redirect(f"/facilities/{fid}?tab=doctors")


@app.post("/facilities/<fid:int>/history")
@login_required("facility.edit")
def facility_history_add(fid):
    """閉院・承継などの状態変更、または任意の変更履歴の追加"""
    f = Facility.get_or_none(Facility.id == fid) or abort(404)
    kind = form_str("kind")
    date = form_date("date") or dt.date.today()
    desc = form_str("description")
    with db.atomic():
        if kind == "閉院":
            f.status = "closed"
        elif kind == "承継":
            f.status = "succeeded"
            sid = form_int("successor_id")
            succ = Facility.get_or_none(Facility.id == sid) if sid else find_facility(form_str("successor_id_label"))
            if succ and succ.id != f.id:
                f.successor = succ
                desc = (desc + "\n" if desc else "") + f"承継先：{succ.name}"
                FacilityHistory.create(facility=succ, date=date, kind="承継", description=f"{f.name} を承継",
                                       created_by=current_user().display_name)
        elif kind == "開院":
            f.status = "active"
        elif kind == "連携登録":
            f.is_registered, f.registered_date = True, date
        elif kind == "連携登録解除":
            f.is_registered = False
        f.updated_at = now()
        f.save()
        FacilityHistory.create(facility=f, date=date, kind=kind, description=desc, created_by=current_user().display_name)
    audit("update", "facility", f.id, f"変更履歴 {kind}")
    flash(f"変更履歴（{kind}）を記録しました")
    redirect(f"/facilities/{fid}?tab=history")


@app.post("/facilities/<fid:int>/delete")
@login_required("admin")
def facility_delete(fid):
    f = Facility.get_or_none(Facility.id == fid) or abort(404)
    if Referral.select().where(Referral.facility == f).exists() or ReverseReferral.select().where(ReverseReferral.facility == f).exists():
        flash("紹介・逆紹介の記録がある連携先は削除できません。「閉院」などの状態で残してください。", "err")
        redirect(f"/facilities/{fid}")
    audit("delete", "facility", f.id, f.name)
    f.delete_instance(recursive=True)
    flash("削除しました")
    redirect("/facilities")


@app.post("/facilities/merge")
@login_required("admin")
def facility_merge():
    """重複登録された連携先を統合（from の紹介・逆紹介等を into に付け替えて from を削除）"""
    src = Facility.get_or_none(Facility.id == form_int("from_id")) or abort(404)
    dst = Facility.get_or_none(Facility.id == form_int("into_id"))
    if not dst:
        dst = find_facility(form_str("into_id_label"))
    if not dst or dst.id == src.id:
        flash("統合先を正しく選んでください", "err")
        redirect(f"/facilities/{src.id}")
    from .models import DischargeContact, EventInvite
    with db.atomic("IMMEDIATE"):
        conflicts = EventInvite.select(EventInvite.event).where(EventInvite.facility == dst)
        if EventInvite.select().where(EventInvite.facility == src, EventInvite.event.in_(conflicts)).exists():
            abort(409, "両施設に同じ連携会の案内があります。出欠と送付履歴を確認し、重複を整理してから統合してください")
        for M in (Referral, ReverseReferral, DischargeContact):
            M.update(facility=dst).where(M.facility == src).execute()
        for M in (FacilityDoctor, FacilityHistory, ContactLog):
            M.update(facility=dst).where(M.facility == src).execute()
        EventInvite.update(facility=dst).where(EventInvite.facility == src).execute()
        Facility.update(successor=dst).where((Facility.successor == src) & (Facility.id != dst)).execute()
        FacilityHistory.create(facility=dst, date=dt.date.today(), kind="その他",
                               description=f"重複登録「{src.name}」(ID{src.id}) を統合", created_by=current_user().display_name)
        name = src.name
        src.delete_instance()
    audit("merge", "facility", dst.id, f"{name} → {dst.name}")
    flash(f"「{name}」を「{dst.name}」に統合しました")
    redirect(f"/facilities/{dst.id}")


# ================================================================== 訪問・面談記録
@app.post("/facilities/<fid:int>/contacts")
@login_required("facility.edit")
def contact_add(fid):
    f = Facility.get_or_none(Facility.id == fid) or abort(404)
    cid = form_int("contact_id")
    c = ContactLog.get_or_none(ContactLog.id == cid) if cid else ContactLog(facility=f)
    if form_str("action") == "delete" and c and c.id:
        c.delete_instance()
        audit("delete", "contact", cid, f.name)
        flash("訪問記録を削除しました")
        redirect(f"/facilities/{fid}?tab=contacts")
    c.date = form_date("date") or dt.date.today()
    c.kind = form_str("kind")
    c.staff = form_str("staff") or current_user().display_name
    c.attendees = form_str("attendees")
    c.summary = form_str("summary")
    c.next_action = form_str("next_action")
    c.next_date = form_date("next_date")
    c.save()
    audit("create" if not cid else "update", "contact", c.id, f.name)
    flash("訪問・面談記録を保存しました")
    redirect(local_path(request.forms.get("back")) or f"/facilities/{fid}?tab=contacts")


@app.route("/contacts")
@login_required("facility.view")
def contact_list():
    q = ContactLog.select().join(Facility)
    kw = query_str("q")
    if kw:
        q = q.where(Facility.name.contains(kw) | ContactLog.summary.contains(kw) | ContactLog.staff.contains(kw))
    if query_str("kind"):
        q = q.where(ContactLog.kind == query_str("kind"))
    if query_str("next"):
        q = q.where(ContactLog.next_date.is_null(False) & (ContactLog.next_date >= dt.date.today()))
    items, p = paginate(q.order_by(ContactLog.date.desc(), ContactLog.id.desc()))
    return render("contacts.html", items=items, p=p, kinds=choices("contact_kind"), title="訪問・面談記録")
