"""管理：ユーザー・病院設定・マスタ・集計定義・監査ログ・バックアップ・API"""
import datetime as dt
import json
import math
import os
import secrets

from bottle import request, response, redirect, abort, static_file

from .core import (app, render, current_user, login_required, audit, flash, form_str, form_int, form_bool, form_date,
                   query_str, paginate, get_setting, set_setting, hash_password, password_problem, ROLES, CAPS,
                   parse_date, fiscal_year_of, fiscal_months)
from .models import (User, Session, AuditLog, Department, Physician, ReplyStage, ChoiceItem, StatVariable,
                     RateDefinition, RateVersion, Facility, Referral, ReverseReferral, db)
from .seed import CHOICES, DEFAULT_SETTINGS
from .stats import validate_formula, FormulaError, period_table
from . import backup as bk

CHOICE_LABELS = {
    "facility_kind": "連携先の種別", "referral_route": "紹介の受付経路", "referral_purpose": "紹介目的",
    "no_show_reason": "未受診の理由", "reverse_reason": "逆紹介の理由", "send_method": "送付方法",
    "contact_kind": "訪問・面談の種別", "history_kind": "連携先の変更履歴の種別", "discharge_kind": "退院前連絡の種別",
}


# ================================================================== ユーザー
@app.route("/admin/users")
@login_required("admin")
def users():
    items = list(User.select().order_by(User.active.desc(), User.role, User.username))
    linked = {p.user_id: p for p in Physician.select().where(Physician.user.is_null(False))}
    return render("users.html", items=items, linked=linked, roles=ROLES, caps=CAPS, title="ユーザー")


@app.route("/admin/users/new", method=["GET", "POST"])
@app.route("/admin/users/<uid:int>", method=["GET", "POST"])
@login_required("admin")
def user_form(uid=None):
    u = User.get_or_none(User.id == uid) if uid else User(role="staff", active=True)
    if u is None:
        abort(404)
    phys = list(Physician.select().order_by(Physician.name))
    if request.method == "POST":
        me = current_user()
        username = form_str("username")
        if not username or not form_str("display_name"):
            flash("ユーザー名と表示名は必須です", "err")
            redirect(request.path)
        if User.select().where((User.username == username) & (User.id != (u.id or 0))).exists():
            flash("そのユーザー名は使われています", "err")
            redirect(request.path)
        role = form_str("role")
        if role not in ROLES:
            abort(400)
        if u.id == me.id and (role != "admin" or not form_bool("active")):
            flash("自分自身の管理者権限・有効状態は変更できません", "err")
            redirect(request.path)
        pw = form_str("password")
        if not u.id and not pw:
            flash("新規ユーザーには初期パスワードが必要です", "err")
            redirect(request.path)
        if pw:
            prob = password_problem(pw)
            if prob:
                flash(prob, "err")
                redirect(request.path)
            u.password_hash = hash_password(pw)
            u.must_change_pw = True
            u.failed_count, u.locked_until = 0, None
        before = (u.role, u.active) if u.id else None
        u.username, u.display_name, u.role = username, form_str("display_name"), role
        u.department = form_str("department")
        u.active = form_bool("active") if u.id else True
        with db.atomic("IMMEDIATE"):
            pid = form_int("physician_id")
            if pid:
                physician = Physician.get_or_none(Physician.id == pid)
                if not physician or physician.user_id not in (None, u.id):
                    abort(409, "医師と他のアカウントとの紐づけを確認してください")
            if uid:
                u.save(only=u.dirty_fields)
            else:
                u.save()
            if pw or not u.active or (before and before[0] != role):
                Session.delete().where(Session.user == u).execute()
            if "physician_id" in request.forms:
                Physician.update(user=None).where(Physician.user == u).execute()
                if pid:
                    Physician.update(user=u).where(Physician.id == pid).execute()
        audit("update" if uid else "create", "user", u.id,
              f"{u.username} 役割={role}" + (f"（変更前 {before}）" if before else "") + ("・パスワード再設定" if pw else ""))
        flash("保存しました" + ("。次回ログイン時にパスワード変更を求めます" if pw else ""))
        redirect("/admin/users")
    linked = Physician.get_or_none(Physician.user == u) if u.id else None
    return render("user_form.html", u=u, roles=ROLES, caps=CAPS, phys=phys, linked=linked,
                  title="ユーザーの編集" if uid else "ユーザーを追加")


@app.post("/admin/users/<uid:int>/unlock")
@login_required("admin")
def user_unlock(uid):
    u = User.get_or_none(User.id == uid) or abort(404)
    u.failed_count, u.locked_until = 0, None
    u.save(only=[User.failed_count, User.locked_until])
    audit("unlock", "user", u.id, u.username)
    flash("ロックを解除しました")
    redirect("/admin/users")


# ================================================================== 病院設定
SETTING_FIELDS = [
    ("病院情報", [("hospital_name", "病院名", "text"), ("unit_name", "部署名", "text"), ("hospital_postal", "郵便番号", "text"),
                ("hospital_address", "所在地", "text"), ("hospital_phone", "代表電話", "text"), ("hospital_fax", "代表FAX", "text"),
                ("unit_phone", "連携室 電話・内線", "text"), ("unit_fax", "連携室 FAX", "text")]),
    ("運用", [("fiscal_start_month", "年度の開始月", "number"), ("due_soon_days", "返書「期限間近」とする日数", "number"),
             ("dormant_months", "紹介途絶とみなす期間（か月）", "number"), ("dormant_min_count", "途絶抽出の対象とする過去12か月の最低紹介件数", "number"),
             ("new_source_months", "新規紹介元とみなす期間（か月）", "number")]),
    ("文面", [("remind_message", "督促一覧の文面", "textarea"), ("fax_cover_note", "FAX送付状の本文（初期値）", "textarea")]),
    ("セキュリティ", [("session_timeout_min", "無操作でログアウトするまでの分数", "number"), ("password_min_length", "パスワード最低文字数", "number"),
                ("lockout_threshold", "ログイン失敗でロックする回数", "number"), ("lockout_minutes", "ロック時間（分）", "number")]),
]


@app.route("/admin/settings", method=["GET", "POST"])
@login_required("admin")
def settings():
    if request.method == "POST":
        limits = {"fiscal_start_month": (1, 12), "password_min_length": (8, 128),
                  "dormant_months": (1, 600), "new_source_months": (1, 600)}
        for _, fields in SETTING_FIELDS:
            for key, label, typ in fields:
                if typ == "number" and key in request.forms:
                    low, high = limits.get(key, (1, 525600))
                    value = form_int(key)
                    if value is None or not low <= value <= high:
                        abort(400, f"{label}は{low}〜{high}で指定してください")
        changed = []
        for _, fields in SETTING_FIELDS:
            for key, label, typ in fields:
                if key not in request.forms:
                    continue
                v = form_str(key)
                if typ == "number":
                    try:
                        int(v)
                    except ValueError:
                        continue
                if get_setting(key) != v:
                    changed.append(label)
                    set_setting(key, v)
        if form_str("api_action") == "issue":
            set_setting("api_token", secrets.token_urlsafe(32))
            changed.append("APIトークン発行")
        elif form_str("api_action") == "revoke":
            set_setting("api_token", "")
            changed.append("APIトークン無効化")
        audit("update", "settings", "", "、".join(changed))
        flash("設定を保存しました")
        redirect("/admin/settings")
    return render("settings.html", groups=SETTING_FIELDS, api_token=get_setting("api_token"), title="病院設定")


# ================================================================== マスタ
@app.route("/masters")
@login_required("admin")
def masters():
    tab = query_str("tab", "dept")
    ctx = dict(tab=tab, title="マスタ・集計定義")
    if tab == "dept":
        ctx["items"] = list(Department.select().order_by(Department.sort, Department.id))
    elif tab == "phys":
        ctx["items"] = list(Physician.select().order_by(Physician.active.desc(), Physician.department, Physician.kana))
        ctx["depts"] = list(Department.select().order_by(Department.sort))
        ctx["users"] = list(User.select().where(User.active == True).order_by(User.display_name))  # noqa
    elif tab == "stages":
        ctx["items"] = list(ReplyStage.select().order_by(ReplyStage.sort))
    elif tab == "choices":
        ctx["groups"] = [(cat, CHOICE_LABELS.get(cat, cat), list(ChoiceItem.select().where(ChoiceItem.category == cat).order_by(ChoiceItem.sort, ChoiceItem.id))) for cat in CHOICES]
    elif tab == "vars":
        ctx["items"] = list(StatVariable.select().order_by(StatVariable.sort))
    elif tab == "rates":
        ctx["defs"] = list(RateDefinition.select().order_by(RateDefinition.sort))
        ctx["variables"] = list(StatVariable.select().order_by(StatVariable.sort))
        # 試算：直近の完了月
        prev = dt.date.today().replace(day=1) - dt.timedelta(days=1)
        ym = f"{prev.year:04d}-{prev.month:02d}"
        ctx["trial_ym"] = ym
        _, rows = period_table([ym])
        ctx["trial"] = rows[0]
    return render("masters.html", **ctx)


@app.post("/masters/<kind>")
@login_required("admin")
def masters_save(kind):
    action = form_str("action")
    iid = form_int("id")
    if kind == "dept":
        if action == "add" and form_str("name"):
            if Department.select().where(Department.name == form_str("name")).exists():
                flash("同じ名称があります", "err")
            else:
                Department.create(name=form_str("name"), code=form_str("code"), sort=form_int("sort", 99) or 99)
        elif iid:
            d = Department.get_by_id(iid)
            d.name, d.code, d.sort, d.active = form_str("name") or d.name, form_str("code"), form_int("sort", 0) or 0, form_bool("active")
            d.save()
    elif kind == "phys":
        if action == "add" and form_str("name"):
            Physician.create(name=form_str("name"), kana=form_str("kana"), department=form_int("department"), code=form_str("code"),
                             user=form_int("user"))
        elif iid:
            p = Physician.get_by_id(iid)
            p.name, p.kana, p.department, p.code = form_str("name") or p.name, form_str("kana"), form_int("department"), form_str("code")
            p.user, p.active = form_int("user"), form_bool("active")
            p.save()
    elif kind == "stages":
        if "due_days" in request.forms and not 0 <= form_int("due_days", -1) <= 36500:
            abort(400, "期限日数を確認してください")
        if action == "add" and form_str("name"):
            ReplyStage.create(name=form_str("name"), due_days=form_int("due_days", 14), base=form_str("base") or "manual",
                              auto_create=form_bool("auto_create"), sort=form_int("sort", 9) or 9)
        elif iid:
            s = ReplyStage.get_by_id(iid)
            s.name, s.due_days, s.base = form_str("name") or s.name, form_int("due_days", s.due_days), form_str("base") or s.base
            s.auto_create, s.sort, s.active = form_bool("auto_create"), form_int("sort", 0) or 0, form_bool("active")
            s.save()
    elif kind == "choices":
        cat = form_str("category")
        if cat not in CHOICES:
            abort(400)
        if action == "add" and form_str("label"):
            ChoiceItem.create(category=cat, label=form_str("label"), sort=form_int("sort", 99) or 99)
        elif iid:
            c = ChoiceItem.get_by_id(iid)
            c.label, c.sort, c.active = form_str("label") or c.label, form_int("sort", 0) or 0, form_bool("active")
            c.save()
    elif kind == "vars":
        if action == "add":
            key = form_str("key")
            import re
            if not re.fullmatch(r"[a-z][a-z0-9_]{1,30}", key):
                flash("キーは半角英小文字で始まる英数字と _ で入力してください（例：first_visit_child）", "err")
            elif StatVariable.select().where(StatVariable.key == key).exists():
                flash("同じキーがあります", "err")
            else:
                StatVariable.create(key=key, label=form_str("label") or key, kind="manual", description=form_str("description"), sort=50)
        elif iid:
            v = StatVariable.get_by_id(iid)
            v.label, v.description = form_str("label") or v.label, form_str("description")
            v.save()
    elif kind == "rates":
        return _rates_save(action)
    else:
        abort(404)
    audit("update", f"master_{kind}", iid or "", action)
    flash("保存しました")
    redirect(f"/masters?tab={kind}")


def _version_end(definition, start):
    end = form_date("valid_to")
    if form_str("valid_to") and (not end or end < start):
        abort(400, "適用終了日が不正です")
    following = (RateVersion.select().where(RateVersion.definition == definition,
                                             RateVersion.valid_from > start)
                 .order_by(RateVersion.valid_from).first())
    if following:
        if end and end >= following.valid_from:
            abort(400, "次の版と適用期間が重なります")
        end = end or following.valid_from - dt.timedelta(days=1)
    return end


def _rates_save(action):
    u = current_user()
    if action == "add_def":
        code = form_str("code")
        if not code or RateDefinition.select().where(RateDefinition.code == code).exists():
            flash("コードが空か、重複しています", "err")
            redirect("/masters?tab=rates")
        d = RateDefinition.create(code=code, name=form_str("name") or code, sort=form_int("sort", 9) or 9, active=True)
        audit("create", "rate_definition", d.id, d.name)
        flash("定義を追加しました。続けて版（算出式）を追加してください")
    elif action == "toggle_def":
        d = RateDefinition.get_by_id(form_int("id"))
        d.active = not d.active
        d.name = form_str("name") or d.name
        d.save()
        audit("update", "rate_definition", d.id, f"表示={'する' if d.active else 'しない'}")
        flash("更新しました")
    elif action == "add_version":
        d = RateDefinition.get_by_id(form_int("def_id"))
        num, den = form_str("numerator"), form_str("denominator")
        try:
            validate_formula(num)
            validate_formula(den)
        except FormulaError as e:
            flash(f"算出式エラー：{e}", "err")
            redirect("/masters?tab=rates")
        vf = form_date("valid_from")
        try:
            multiplier = float(form_str("multiplier") or 100)
        except ValueError:
            abort(400, "倍率が不正です")
        if not math.isfinite(multiplier) or multiplier <= 0:
            abort(400, "倍率は正の有限値で指定してください")
        if not vf or vf.day != 1:
            flash("適用開始日は月初を指定してください", "err")
            redirect("/masters?tab=rates")
        with db.atomic("IMMEDIATE"):
            if RateVersion.select().where(RateVersion.definition == d, RateVersion.valid_from == vf).exists():
                abort(400, "同じ開始日の版があります")
            end = _version_end(d, vf)
            # 直前の版の適用終了日を自動で閉じる（履歴は残す）
            prev = (RateVersion.select().where((RateVersion.definition == d) & (RateVersion.valid_from < vf) &
                                               (RateVersion.valid_to.is_null() | (RateVersion.valid_to >= vf)))
                    .order_by(RateVersion.valid_from.desc()).first())
            if prev:
                prev.valid_to = vf - dt.timedelta(days=1)
                prev.save()
            v = RateVersion.create(definition=d, valid_from=vf, valid_to=end, numerator=num, denominator=den,
                                   multiplier=multiplier, source_note=form_str("source_note"),
                                   is_sample=form_bool("is_sample"), created_by=u.display_name)
        audit("create", "rate_version", v.id, f"{d.name} {vf}〜 ({num})/({den})")
        flash(f"{d.name} に {vf:%Y/%m/%d} 適用の版を追加しました")
    elif action == "edit_version":
        v = RateVersion.get_by_id(form_int("id"))
        v.valid_to = _version_end(v.definition, v.valid_from)
        v.source_note = form_str("source_note")
        v.is_sample = form_bool("is_sample")
        v.save()
        audit("update", "rate_version", v.id, "適用終了日・根拠")
        flash("版を更新しました（算出式を変える場合は新しい版を追加してください）")
    redirect("/masters?tab=rates")


# ================================================================== 監査ログ
@app.route("/admin/audit")
@login_required("admin")
def audit_log():
    q = AuditLog.select()
    if query_str("user"):
        q = q.where(AuditLog.username == query_str("user"))
    if query_str("action"):
        q = q.where(AuditLog.action == query_str("action"))
    if query_str("target"):
        q = q.where(AuditLog.target == query_str("target"))
    if query_str("patient"):
        q = q.where(AuditLog.patient_related == True)  # noqa
    if query_str("kw"):
        q = q.where(AuditLog.detail.contains(query_str("kw")) | (AuditLog.target_id == query_str("kw")))
    d1, d2 = parse_date(query_str("from")), parse_date(query_str("to"))
    if d1:
        q = q.where(AuditLog.ts >= dt.datetime.combine(d1, dt.time()))
    if d2:
        q = q.where(AuditLog.ts < dt.datetime.combine(d2 + dt.timedelta(days=1), dt.time()))
    items, p = paginate(q.order_by(AuditLog.ts.desc(), AuditLog.id.desc()), 100)
    actions = [a.action for a in AuditLog.select(AuditLog.action).distinct().order_by(AuditLog.action)]
    targets = [a.target for a in AuditLog.select(AuditLog.target).distinct().where(AuditLog.target != "").order_by(AuditLog.target)]
    users = [u.username for u in User.select().order_by(User.username)]
    return render("audit.html", items=items, p=p, actions=actions, targets=targets, users=users, title="監査ログ")


# ================================================================== バックアップ
@app.route("/admin/backup")
@login_required("admin")
def backup_page():
    from .core import demo_mode
    return render("backup.html", backups=[] if demo_mode() else bk.list_backups(), backup_dir=bk.BACKUP_DIR, title="バックアップ")


@app.post("/admin/backup")
@login_required("admin")
def backup_do():
    from .core import demo_mode
    if demo_mode():
        abort(403)
    action = form_str("action")
    if action == "create":
        path = bk.make_backup("manual")
        audit("backup", "database", "", os.path.basename(path))
        flash(f"バックアップを作成しました：{os.path.basename(path)}")
    elif action == "restore_upload":
        up = request.files.get("file")
        if not up:
            flash("ファイルを選んでください", "err")
            redirect("/admin/backup")
        os.makedirs(bk.BACKUP_DIR, exist_ok=True)
        tmp = os.path.join(bk.BACKUP_DIR, f"upload_{secrets.token_hex(6)}.db")
        try:
            up.save(tmp)
            before = bk.restore_from(tmp)
            audit("restore", "database", "", f"アップロード {up.raw_filename}（復元前の退避 {os.path.basename(before)}）")
            flash(f"復元しました。復元前の状態は {os.path.basename(before)} に退避しています。再ログインし、必要ならAPIトークンを再発行してください。")
        except ValueError as e:
            flash(str(e), "err")
        finally:
            if os.path.isfile(tmp):
                os.remove(tmp)
    elif action == "restore":
        name = form_str("name")
        path = bk.backup_path(name)
        if path is None:
            abort(404)
        try:
            before = bk.restore_from(path)
            audit("restore", "database", "", f"{name}（復元前の退避 {os.path.basename(before)}）")
            flash(f"{name} から復元しました。復元前の状態は {os.path.basename(before)} に退避しています。")
        except ValueError as e:
            flash(str(e), "err")
    elif action == "delete":
        name = form_str("name")
        path = bk.backup_path(name)
        if path is None:
            abort(404)
        os.remove(path)
        audit("delete", "backup", "", name)
        flash("削除しました")
    redirect("/admin/backup")


@app.route("/admin/backup/download/<name>")
@login_required("admin")
def backup_download(name):
    from .core import demo_mode
    if demo_mode():
        abort(403)
    if not bk.backup_path(name):
        abort(404)
    audit("download", "backup", "", name)
    return static_file(name, root=bk.BACKUP_DIR, download=name)


# ================================================================== 読み取り専用 API（同シリーズ製品・院内BIからの取り込み用）
def _api_auth():
    token = get_setting("api_token")
    auth = request.headers.get("Authorization", "")
    given = auth[7:] if auth.startswith("Bearer ") else ""
    import hmac
    if not token or not given.isascii() or not hmac.compare_digest(given, token):
        abort(401, "APIトークンが無効です")


@app.route("/api/v1/facilities")
def api_facilities():
    _api_auth()
    audit("api", "facility", "", "facilities")
    response.content_type = "application/json; charset=utf-8"
    rows = [{"id": f.id, "code": f.code, "name": f.name, "kind": f.kind, "area": f.area, "address": f.address,
             "phone": f.phone, "fax": f.fax, "is_registered": f.is_registered, "status": f.status}
            for f in Facility.select().order_by(Facility.id)]
    return json.dumps(rows, ensure_ascii=False)


@app.route("/api/v1/stats/monthly")
def api_monthly():
    """患者情報を含まない月次集計のみを返す"""
    _api_auth()
    from .routes_stats import _fy
    fy = _fy()
    defs, rows = period_table(fiscal_months(fy))
    audit("api", "monthly", fy, "stats/monthly")
    response.content_type = "application/json; charset=utf-8"
    out = [{"ym": r["ym"], "variables": r["vars"],
            "rates": {x["definition"].code: x["value"] for x in r["rates"]}} for r in rows]
    return json.dumps({"fiscal_year": fy, "months": out}, ensure_ascii=False)


@app.route("/api/v1/replies/summary")
def api_reply_summary():
    """返書の未完了・期限超過件数（院内ポータル等の表示用、患者情報なし）"""
    _api_auth()
    today = dt.date.today()
    from .services import open_replies_query
    from .models import ReplyLetter
    q = open_replies_query()
    response.content_type = "application/json; charset=utf-8"
    return json.dumps({"open": q.count(), "overdue": q.where(ReplyLetter.due_date < today).count(), "as_of": today.isoformat()})
