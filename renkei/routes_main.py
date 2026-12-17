"""ログイン・初期設定・ダッシュボード・通知"""
import datetime as dt
import os

import bottle
from bottle import request, redirect, static_file, abort

from .core import (app, checked_id, render, current_user, login_required, login_user, logout_user, audit, flash, form_str,
                   check_password, hash_password, password_problem, get_int, get_setting, set_setting, now,
                   BASE_DIR, local_path, has_cap, client_ip)
from .models import (User, Referral, ReplyLetter, ReverseReferral, Notification, Facility, ContactLog, db)
from .services import open_replies_query


@app.route("/static/<path:path>")
def static(path):
    return static_file(path, root=os.path.join(BASE_DIR, "static"))


@app.route("/healthz")
def healthz():
    return {"status": "ok"}


# ------------------------------------------------------------------ 初回セットアップ
@app.route("/setup", method=["GET", "POST"])
def setup():
    if User.select().exists():
        redirect("/login")
    error = ""
    if request.method == "POST":
        hospital = form_str("hospital_name")
        username = form_str("username")
        name = form_str("display_name")
        pw = form_str("password")
        prob = password_problem(pw)
        if not (hospital and username and name):
            error = "すべての項目を入力してください"
        elif prob:
            error = prob
        else:
            with db.atomic("IMMEDIATE"):
                if User.select().exists():
                    abort(409, "初期設定済みです")
                set_setting("hospital_name", hospital)
                set_setting("unit_name", form_str("unit_name") or "地域医療連携室")
                set_setting("setup_done", "1")
                u = User.create(username=username, display_name=name, role="admin", password_hash=hash_password(pw))
            audit("setup", "user", u.id, "初回セットアップで管理者を作成", user=u)
            login_user(u)
            flash("初期設定が完了しました。続けて「病院設定」「マスタ」を確認してください。")
            redirect("/admin/settings")
    return render("setup.html", error=error, title="初期設定")


# ------------------------------------------------------------------ ログイン
@app.route("/login", method=["GET", "POST"])
def login():
    if not User.select().exists():
        redirect("/setup")
    if current_user():
        redirect("/")
    error = ""
    nxt = request.query.get("next") or request.forms.get("next") or "/"
    if not local_path(nxt):
        nxt = "/"
    if request.method == "POST":
        username = form_str("username")
        pw = form_str("password")
        u = User.get_or_none(User.username == username)
        if u and u.locked_until and u.locked_until > now():
            error = "一定回数ログインに失敗したため、しばらくロックされています。時間をおいて再度お試しください。"
            audit("login_locked", "user", u.id, f"ip={client_ip()}", user=u)
        elif u and u.active and check_password(pw, u.password_hash):
            with db.atomic("IMMEDIATE"):
                # パスワード照合中の無効化・再設定・ロックを再確認
                u = User.get_or_none(User.id == u.id, User.password_hash == u.password_hash)
                if not u or not u.active or (u.locked_until and u.locked_until > now()):
                    abort(403, "ログイン状態が変わりました。再試行してください")
                login_user(u)
                audit("login", "user", u.id, user=u)
            redirect(nxt)
        else:
            error = "ユーザー名またはパスワードが違います"
            if u:
                with db.atomic("IMMEDIATE"):
                    u = User.get_by_id(u.id)
                    if not u.locked_until or u.locked_until <= now():
                        u.failed_count += 1
                        if u.failed_count >= get_int("lockout_threshold", 5):
                            u.locked_until = now() + dt.timedelta(minutes=get_int("lockout_minutes", 15))
                            u.failed_count = 0
                        u.save(only=[User.failed_count, User.locked_until])
            audit("login_failed", "user", u.id if u else "", f"username={username}", user=u)
    return render("login.html", error=error, next=nxt, title="ログイン")


@app.post("/logout")
def logout():
    u = current_user()
    if u:
        audit("logout", "user", u.id)
    logout_user()
    redirect("/login")


@app.route("/account/password", method=["GET", "POST"])
@login_required()
def account_password():
    u = current_user()
    error = ""
    if request.method == "POST":
        cur, new, new2 = form_str("current"), form_str("new"), form_str("new2")
        prob = password_problem(new)
        if not check_password(cur, u.password_hash):
            error = "現在のパスワードが違います"
        elif new != new2:
            error = "新しいパスワードが一致しません"
        elif prob:
            error = prob
        else:
            u.password_hash = hash_password(new)
            u.must_change_pw = False
            from .models import Session
            from .core import current_session
            with db.atomic("IMMEDIATE"):
                if not Session.select().where(Session.sid == current_session().sid).exists():
                    abort(403)
                u.save(only=[User.password_hash, User.must_change_pw])
                Session.delete().where(Session.user == u).execute()
                login_user(u)
            audit("password_change", "user", u.id)
            flash("パスワードを変更しました")
            redirect("/")
    return render("password.html", error=error, title="パスワード変更")


# ------------------------------------------------------------------ ダッシュボード
@app.route("/")
@login_required()
def dashboard():
    u = current_user()
    today = dt.date.today()
    soon = today + dt.timedelta(days=get_int("due_soon_days", 3))
    ctx = {"title": "ダッシュボード"}
    if has_cap(u, "referral.view"):
        openq = open_replies_query()
        ctx["overdue"] = openq.where(ReplyLetter.due_date < today).count()
        ctx["due_soon"] = openq.where(ReplyLetter.due_date.between(today, soon)).count()
        ctx["unsent"] = ReplyLetter.select().where(ReplyLetter.status == "written").count()
        ctx["today_appts"] = list(Referral.select().where((Referral.appointment_date == today) & (Referral.status == "booked")).order_by(Referral.appointment_time))
        ctx["unconfirmed"] = Referral.select().where((Referral.appointment_date < today) & (Referral.status == "booked")).count()
        ctx["rev_waiting"] = ReverseReferral.select().where((ReverseReferral.report_status == "waiting") & (ReverseReferral.date < today - dt.timedelta(days=60))).count()
        ctx["worst"] = list(openq.where(ReplyLetter.due_date < today).order_by(ReplyLetter.due_date).limit(8))
        ms = today.replace(day=1)
        ctx["month_ref"] = Referral.select().where((Referral.received_date.between(ms, today)) & (Referral.status != "cancelled")).count()
        ctx["month_rev"] = ReverseReferral.select().where(ReverseReferral.date.between(ms, today)).count()
        ctx["next_contacts"] = list(ContactLog.select().where(ContactLog.next_date.between(today, today + dt.timedelta(days=14))).order_by(ContactLog.next_date).limit(6))
    if has_cap(u, "reply.own"):
        from .models import Physician
        phs = list(Physician.select().where(Physician.user == u, Physician.active == True))
        if phs:
            mine = ReplyLetter.select().where(ReplyLetter.physician.in_(phs), ReplyLetter.status == "pending")
            ctx["my_open"] = mine.count()
            ctx["my_overdue"] = mine.where(ReplyLetter.due_date < today).count()
        else:
            ctx["my_open"] = None
    ctx["notes"] = list(Notification.select().where((Notification.user == u) & (Notification.read == False)).order_by(Notification.created_at.desc()).limit(5))  # noqa
    return render("dashboard.html", **ctx)


@app.route("/notifications")
@login_required()
def notifications():
    u = current_user()
    items = list(Notification.select().where(Notification.user == u).order_by(Notification.created_at.desc()).limit(100))
    return render("notifications.html", items=items, title="通知")


@app.post("/notifications/read")
@login_required()
def notifications_read():
    u = current_user()
    nid = request.forms.get("id")
    q = Notification.update(read=True).where(Notification.user == u)
    if nid:
        q = q.where(Notification.id == checked_id(nid))
    q.execute()
    redirect("/notifications")


@app.route("/facilities/search.json")
@login_required(any_caps=["facility.view", "referral.edit"])
def facility_search():
    q = (request.query.getunicode("q") or "").strip()
    bottle.response.content_type = "application/json"
    if not q:
        return "[]"
    fs = (Facility.select().where((Facility.name.contains(q)) | (Facility.kana.contains(q)) | (Facility.code == q))
          .order_by(Facility.status, Facility.kana).limit(20))
    import json
    bottle.response.content_type = "application/json"
    return json.dumps([{"id": f.id, "label": f.name + ("" if f.status == "active" else f"（{f.status_label}）")} for f in fs], ensure_ascii=False)
