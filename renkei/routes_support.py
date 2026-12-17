"""連携業務の補助：連携会・研修会の案内、宛名ラベル、FAX送付状"""
import datetime as dt

from bottle import request, redirect, abort

from .core import (app, checked_id, local_path, render, current_user, login_required, audit, flash, form_str, form_int, form_bool, form_date,
                   query_str, get_setting, set_setting)
from .models import LiaisonEvent, EventInvite, Facility, db
from .services import choices


def _facility_filter(q, src):
    src = src.decode()
    kinds = [k for k in src.getall("kinds") if k]
    if kinds:
        q = q.where(Facility.kind.in_(kinds))
    area = (src.get("area") or "").strip()
    if area:
        q = q.where(Facility.area == area)
    if src.get("registered"):
        q = q.where(Facility.is_registered == True)  # noqa
    return q


@app.route("/support")
@login_required("facility.edit")
def support_home():
    events = list(LiaisonEvent.select().order_by(LiaisonEvent.date.desc(nulls="LAST")))
    areas = [a.area for a in Facility.select(Facility.area).distinct().where(Facility.area != "").order_by(Facility.area)]
    return render("support.html", events=events, kinds=choices("facility_kind"), areas=areas, title="連携会・案内送付")


@app.post("/support/events")
@login_required("facility.edit")
def event_create():
    e = LiaisonEvent.create(name=form_str("name") or "連携会", date=form_date("date"), venue=form_str("venue"),
                            description=form_str("description"))
    audit("create", "event", e.id, e.name)
    redirect(f"/support/events/{e.id}")


@app.route("/support/events/<eid:int>")
@login_required("facility.edit")
def event_detail(eid):
    e = LiaisonEvent.get_or_none(LiaisonEvent.id == eid) or abort(404)
    invites = list(EventInvite.select().join(Facility).where(EventInvite.event == e).order_by(Facility.kana))
    areas = [a.area for a in Facility.select(Facility.area).distinct().where(Facility.area != "").order_by(Facility.area)]
    stats = {"total": len(invites), "sent": sum(1 for i in invites if i.sent),
             "yes": sum(1 for i in invites if i.attendance == "出席"), "people": sum(i.attendees or 0 for i in invites)}
    return render("event.html", e=e, invites=invites, kinds=choices("facility_kind"), areas=areas, stats=stats,
                  title=e.name)


@app.post("/support/events/<eid:int>")
@login_required("facility.edit")
def event_update(eid):
    e = LiaisonEvent.get_or_none(LiaisonEvent.id == eid) or abort(404)
    action = form_str("action")
    if action == "edit":
        e.name, e.date, e.venue, e.description = form_str("name"), form_date("date"), form_str("venue"), form_str("description")
        e.save()
        flash("保存しました")
    elif action == "add":
        q = _facility_filter(Facility.select().where((Facility.status == "active") & (Facility.send_dm == True)), request.forms)  # noqa
        existing = {i.facility_id for i in EventInvite.select(EventInvite.facility).where(EventInvite.event == e)}
        n = 0
        with db.atomic():
            for f in q:
                if f.id not in existing:
                    EventInvite.create(event=e, facility=f, addressee=f.representative, attendance="未回答")
                    n += 1
        flash(f"送付先を{n}件追加しました（案内送付「送らない」の連携先・閉院等は除外）")
    elif action == "add_one":
        fid = form_int("facility_id")
        f = Facility.get_or_none(Facility.id == fid) if fid else None
        if f and not EventInvite.select().where((EventInvite.event == e) & (EventInvite.facility == f)).exists():
            EventInvite.create(event=e, facility=f, addressee=f.representative, attendance="未回答")
            flash(f"{f.name} を追加しました")
    elif action == "update_invites":
        with db.atomic():
            for inv in EventInvite.select().where(EventInvite.event == e):
                if form_str(f"del_{inv.id}"):
                    inv.delete_instance()
                    continue
                if f"to_{inv.id}" not in request.forms:
                    continue
                inv.sent = form_bool(f"sent_{inv.id}")
                inv.attendance = form_str(f"att_{inv.id}") or inv.attendance
                inv.attendees = form_int(f"num_{inv.id}", 0) or 0
                inv.addressee = form_str(f"to_{inv.id}")
                inv.save()
        flash("送付先・出欠を保存しました")
    elif action == "mark_all_sent":
        EventInvite.update(sent=True).where(EventInvite.event == e).execute()
        flash("すべて送付済にしました")
    elif action == "delete":
        e.delete_instance(recursive=True)
        flash("削除しました")
        redirect("/support")
    audit("update", "event", e.id, action)
    redirect(f"/support/events/{eid}")


def _label_rows(src):
    eid = src.get("event")
    if eid and str(eid).isdigit():
        invs = EventInvite.select().join(Facility).where(EventInvite.event == checked_id(eid)).order_by(Facility.kana)
        return [(i.facility, i.addressee) for i in invs]
    q = _facility_filter(Facility.select().where((Facility.status == "active") & (Facility.send_dm == True)), src)  # noqa
    return [(f, f.representative) for f in q.order_by(Facility.kana)]


@app.route("/support/labels")
@login_required("facility.edit")
def labels():
    """宛名ラベル（A4 12面を初期値。余白は設定でmm調整）"""
    rows = _label_rows(request.query)
    honor = query_str("honor", "先生")
    skip = checked_id(query_str("skip") or "0")
    if skip > 11:
        abort(400, "最初の空き面数は0〜11です")
    layout = {"top": get_setting("label_top_mm") or "21.5", "left": get_setting("label_left_mm") or "18.6",
              "gap": get_setting("label_gap_mm") or "2.5"}
    audit("print", "labels", query_str("event"), f"宛名ラベル {len(rows)}件")
    pages = []
    cells = [None] * skip + rows
    for i in range(0, len(cells), 12):
        pages.append(cells[i:i + 12])
    return render("labels.html", pages=pages, honor=honor, layout=layout, count=len(rows), skip=skip, title="宛名ラベル")


@app.post("/support/labels/layout")
@login_required("facility.edit")
def labels_layout():
    with db.atomic():
        for k in ("label_top_mm", "label_left_mm", "label_gap_mm"):
            try:
                size = float(form_str(k))
            except ValueError:
                abort(400, "余白と列間は数値で指定してください")
            if not 0 <= size <= 100:
                abort(400, "余白と列間は0〜100 mmです")
            set_setting(k, f"{size:.1f}")
    flash("ラベル位置を保存しました")
    redirect(local_path(request.forms.get("back")) or "/support")


@app.route("/support/list")
@login_required("facility.edit")
def send_list():
    """案内送付先リスト（印刷用）"""
    rows = _label_rows(request.query)
    audit("print", "send_list", query_str("event"), f"送付先リスト {len(rows)}件")
    ev = LiaisonEvent.get_or_none(LiaisonEvent.id == checked_id(query_str("event"))) if query_str("event").isdigit() else None
    return render("send_list.html", rows=rows, ev=ev, title="案内送付先リスト")


@app.route("/support/fax/<fid:int>", method=["GET", "POST"])
@login_required("facility.edit")
def fax_cover(fid):
    f = Facility.get_or_none(Facility.id == fid) or abort(404)
    if request.method == "POST":
        items = [x.strip() for x in request.forms.decode().getall("doc") if x.strip()]
        data = dict(to_name=form_str("to_name"), to_person=form_str("to_person"), pages=form_str("pages"),
                    subject=form_str("subject"), body=form_str("body"), docs=items,
                    date=form_date("date") or dt.date.today(), sender=form_str("sender"), urgent=form_bool("urgent"),
                    confidential=form_bool("confidential"))
        audit("print", "fax_cover", f.id, f"{f.name} 枚数={data['pages']}")
        return render("fax_cover.html", f=f, d=data, title="FAX送付状")
    return render("fax_form.html", f=f, title="FAX送付状の作成")

