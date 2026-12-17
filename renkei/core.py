"""Web共通基盤：設定・認証・権限・CSRF・監査ログ・テンプレート描画"""
import datetime as dt
import base64
import re
import functools
import hashlib
import hmac
import os
import secrets

import bottle
from bottle import request, response, redirect, abort
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .config import DATA_DIR, get_bool, get_float
from .models import Setting, User, Session, AuditLog, Notification, db, now

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(BASE_DIR)
VERSION = "0.9.1"

app = bottle.Bottle()
bottle.BaseRequest.MEMFILE_MAX = 20 * 1024 * 1024  # CSV/バックアップのアップロード用

# ----------------------------------------------------------------- 設定


def get_setting(key, default=""):
    s = Setting.get_or_none(Setting.key == key)
    return s.value if s else default


def get_int(key, default=0):
    try:
        return int(get_setting(key, str(default)))
    except (TypeError, ValueError):
        return default


def set_setting(key, value):
    Setting.insert(key=key, value=str(value)).on_conflict_replace().execute()


def demo_mode():
    return get_bool("DEMO", "RENKEI_DEMO", False)


def secret_key():
    path = os.path.join(DATA_DIR, "secret.key")
    os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        key = f.read().strip()
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise RuntimeError("secret.key の形式が不正です")
    return bytes.fromhex(key)


# ----------------------------------------------------------------- 権限
CAPS = {
    "patient.view": "患者氏名を含む紹介・逆紹介の閲覧",
    "referral.view": "紹介・逆紹介・返書の一覧閲覧（患者名はマスク）",
    "referral.edit": "紹介・逆紹介・退院前連絡の登録・編集",
    "reply.manage": "返書の期限設定・送付記録・督促",
    "reply.own": "自分が担当の返書の確認・作成済登録",
    "facility.view": "連携先台帳の閲覧",
    "facility.edit": "連携先台帳・訪問記録・連携会の編集",
    "stats.view": "集計・分析・帳票の閲覧",
    "stats.input": "月次の手入力値（初診患者数など）の入力",
    "csv.import": "CSV取込",
    "csv.export": "CSV出力",
    "admin": "ユーザー・設定・マスタ・監査ログ・バックアップ",
}

ROLES = {
    "admin": ("管理者", list(CAPS.keys())),
    "staff": ("地域連携室", ["patient.view", "referral.view", "referral.edit", "reply.manage", "facility.view",
                         "facility.edit", "stats.view", "stats.input", "csv.import", "csv.export"]),
    "manager": ("管理職", ["patient.view", "referral.view", "facility.view", "stats.view", "csv.export"]),
    "doctor": ("医師", ["reply.own", "facility.view"]),
    "iji": ("医事課", ["referral.view", "facility.view", "stats.view", "stats.input", "csv.import"]),
    "viewer": ("閲覧のみ", ["facility.view", "stats.view"]),
}


def role_label(role):
    return ROLES.get(role, (role, []))[0]


def has_cap(user, cap):
    if not user:
        return False
    return cap in ROLES.get(user.role, ("", []))[1]


# ----------------------------------------------------------------- パスワード


def hash_password(pw):
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 600000).hex()
    return f"pbkdf2_sha256$600000${salt}${h}"


def check_password(pw, stored):
    try:
        algo, it, salt, h = stored.split("$")
        if algo != "pbkdf2_sha256" or not 1 <= int(it) <= 2000000:
            return False
        calc = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), int(it)).hex()
        return hmac.compare_digest(calc, h)
    except (ValueError, AttributeError):
        return False


def password_problem(pw):
    n = get_int("password_min_length", 8)
    if pw != pw.strip():
        return "先頭・末尾に空白は使えません"
    if len(pw) < n:
        return f"パスワードは{n}文字以上にしてください"
    if not any(c.isdigit() for c in pw) or not any(c.isalpha() for c in pw):
        return "パスワードは英字と数字を混ぜてください"
    return None


# ----------------------------------------------------------------- セッション
COOKIE = "rn_sid"


def current_user():
    return request.environ.get("rn.user")


def current_session():
    return request.environ.get("rn.session")


def client_ip():
    return request.environ.get("REMOTE_ADDR", "")


def local_path(value):
    if (value and value.startswith("/") and not value.startswith("//")
            and "\\" not in value and all(ord(c) >= 32 for c in value)):
        return value
    return None


def login_user(user):
    sid = secrets.token_urlsafe(32)
    Session.create(sid=sid, user=user, csrf=secrets.token_urlsafe(24), ip=client_ip())
    response.set_cookie(COOKIE, sid, httponly=True, samesite="Lax", path="/",
                        secure=get_bool("SECURE_COOKIE", "RENKEI_SECURE_COOKIE", False))
    user.last_login = now()
    user.failed_count = 0
    user.locked_until = None
    user.save(only=[User.last_login, User.failed_count, User.locked_until])


def logout_user():
    s = current_session()
    if s:
        Session.delete().where(Session.sid == s.sid).execute()
    response.delete_cookie(COOKIE, path="/")


@app.hook("before_request")
def _load_session():
    if request.method == "POST":
        if request.content_length < 0:
            abort(411)
        if request.content_length > bottle.BaseRequest.MEMFILE_MAX:
            abort(413, "リクエスト全体は20 MiBまでです")
    db.connect(reuse_if_open=True)
    request.environ["rn.user"] = None
    request.environ["rn.session"] = None
    if request.path.startswith("/static/"):
        return
    if request.path in ("/login", "/setup"):
        token = request.get_cookie("rn_form", "")
        if request.method == "POST":
            given = request.forms.get("_csrf", "")
            if (not re.fullmatch(r"[A-Za-z0-9_-]{43}", token) or not given.isascii()
                    or not hmac.compare_digest(token, given)):
                abort(403, "画面を再読み込みしてください")
        elif not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            token = secrets.token_urlsafe(32)
            response.set_cookie("rn_form", token, httponly=True, samesite="Strict", path="/",
                                secure=get_bool("SECURE_COOKIE", "RENKEI_SECURE_COOKIE", False))
        request.environ["rn.form"] = token
    sid = request.get_cookie(COOKIE)
    if not sid:
        return
    s = Session.get_or_none(Session.sid == sid)
    if not s:
        return
    timeout = get_int("session_timeout_min", 60)
    if s.last_seen < now() - dt.timedelta(minutes=timeout):
        s.delete_instance()
        return
    user = s.user
    if not user.active:
        return
    if (now() - s.last_seen).total_seconds() > 30:
        s.last_seen = now()
        s.save()
    request.environ["rn.user"] = user
    request.environ["rn.session"] = s
    # CSRF：POSTはすべてトークン必須（ログイン・初期設定は別途チェック）
    if request.method == "POST" and not request.path.startswith("/api/"):
        token = request.forms.get("_csrf") or request.headers.get("X-CSRF-Token", "")
        if not token.isascii() or not hmac.compare_digest(token, s.csrf):
            abort(403, "CSRFトークンが一致しません。画面を再読み込みしてください。")


@app.hook("after_request")
def _security_headers():
    response.set_header("Content-Security-Policy", "base-uri 'none'; object-src 'none'; frame-ancestors 'self'; form-action 'self'")
    response.set_header("X-Frame-Options", "SAMEORIGIN")
    response.set_header("X-Content-Type-Options", "nosniff")
    response.set_header("Referrer-Policy", "same-origin")
    if not request.path.startswith("/static/"):
        response.set_header("Cache-Control", "no-store")


def login_required(cap=None, any_caps=None):
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **kw):
            user = current_user()
            if not user:
                nxt = request.fullpath
                if request.query_string:
                    nxt += "?" + request.query_string
                redirect("/login?next=" + bottle.urlquote(nxt))
            if user.must_change_pw and request.path not in ("/account/password", "/logout"):
                redirect("/account/password")
            if cap and not has_cap(user, cap):
                abort(403, "この操作の権限がありません")
            if any_caps and not any(has_cap(user, c) for c in any_caps):
                abort(403, "この操作の権限がありません")
            return fn(*a, **kw)
        return wrapper
    return deco


# ----------------------------------------------------------------- 監査ログ


def audit(action, target="", target_id="", detail="", patient_related=False, user=None):
    user = user or current_user()
    try:
        ip = client_ip()
    except Exception:
        ip = ""
    AuditLog.create(user_id=user.id if user else None, username=user.username if user else "",
                    action=action, target=target, target_id=str(target_id or ""), detail=detail[:2000],
                    ip=ip, patient_related=patient_related)


def notify(user, message, link=""):
    Notification.create(user=user, message=message, link=link)


# ----------------------------------------------------------------- フラッシュメッセージ


def flash(msg, kind="ok"):
    # Cookieには署名付きのUTF-8文字列のみを格納する
    payload = base64.urlsafe_b64encode(f"{kind}|{msg[:600]}".encode()).decode()
    signature = hmac.new(secret_key(), payload.encode(), "sha256").hexdigest()
    response.set_cookie("rn_flash", signature + "." + payload, path="/", httponly=True,
                        secure=get_bool("SECURE_COOKIE", "RENKEI_SECURE_COOKIE", False), samesite="Lax")


def pop_flash():
    value = request.get_cookie("rn_flash")
    if not value:
        return None
    response.delete_cookie("rn_flash", path="/")
    signature, _, payload = value.partition(".")
    expected = hmac.new(secret_key(), payload.encode(), "sha256").hexdigest()
    if not signature.isascii() or not hmac.compare_digest(signature, expected):
        return None
    kind, _, msg = base64.urlsafe_b64decode(payload).decode().partition("|")
    return {"kind": kind, "msg": msg}


# ----------------------------------------------------------------- 患者名マスク


def can_see_patient(user, physician=None):
    if has_cap(user, "patient.view"):
        return True
    if physician is not None and has_cap(user, "reply.own"):
        return physician.active and physician.user_id == user.id
    return False


def mask_name(name):
    if not name:
        return ""
    return name[0] + "＊" * min(max(len(name) - 1, 1), 4)


def patient_display(patient, user=None, physician=None, force_mask=False):
    """一覧に出す患者表示。権限がなければマスク。設定で一覧マスクも可能"""
    if not patient:
        return "—"
    user = user or current_user()
    if not can_see_patient(user, physician):
        return f"{mask_name(patient.kana or patient.name)}（ID末尾{patient.patient_no[-2:]}）"
    if force_mask:
        return f"{mask_name(patient.name)}（{patient.patient_no}）"
    return f"{patient.name}（{patient.patient_no}）"


# ----------------------------------------------------------------- テンプレート
jenv = Environment(loader=FileSystemLoader(os.path.join(BASE_DIR, "templates")),
                   autoescape=select_autoescape(["html"]), trim_blocks=True, lstrip_blocks=True)

WEEK = "月火水木金土日"


def fmt_date(d, with_week=False):
    if not d:
        return ""
    if isinstance(d, str):
        return d
    s = f"{d.year}/{d.month:02d}/{d.day:02d}"
    if with_week:
        s += f"({WEEK[d.weekday()]})"
    return s


def fmt_dt(d):
    return d.strftime("%Y/%m/%d %H:%M") if d else ""


def wareki(d):
    if not d:
        return ""
    if d >= dt.date(2019, 5, 1):
        y = d.year - 2018
        return f"令和{'元' if y == 1 else y}年{d.month}月{d.day}日"
    y = d.year - 1988
    return f"平成{y}年{d.month}月{d.day}日"


jenv.filters["d"] = fmt_date
jenv.filters["dw"] = lambda d: fmt_date(d, True)
jenv.filters["dt"] = fmt_dt
jenv.filters["wareki"] = wareki
jenv.filters["num"] = lambda v: "" if v is None else (f"{v:,.0f}" if isinstance(v, (int, float)) and float(v).is_integer() else (f"{v:,.1f}" if isinstance(v, (int, float)) else v))
jenv.globals["role_label"] = role_label
jenv.globals["ROLES"] = ROLES
jenv.globals["CAPS"] = CAPS
jenv.globals["VERSION"] = VERSION
jenv.globals["opts"] = lambda objs, attr="name": [(o.id, getattr(o, attr)) for o in objs]


def render(name, **ctx):
    user = current_user()
    sess = current_session()
    unread = 0
    if user:
        unread = Notification.select().where((Notification.user == user) & (Notification.read == False)).count()  # noqa
    ctx.setdefault("title", "")
    base = dict(
        user=user,
        csrf=sess.csrf if sess else request.environ.get("rn.form", ""),
        cap=lambda c: has_cap(user, c),
        flash=pop_flash(),
        hospital_name=get_setting("hospital_name"),
        unit_name=get_setting("unit_name"),
        demo=demo_mode(),
        source_url=os.environ.get("RENKEI_SOURCE_URL", "https://github.com/monou-jp/RenkeiNavi"),
        unread=unread,
        today=dt.date.today(),
        path=request.path,
        q=request.query,
        path_qs=request.query_string,
        now=now(),
        pdisp=lambda p, physician=None: patient_display(p, user, physician),
        setting=get_setting,
    )
    base.update(ctx)
    return jenv.get_template(name).render(**base)


# ----------------------------------------------------------------- 入力ヘルパ


def form_str(name, default=""):
    v = request.forms.getunicode(name)
    if v is None:
        return default
    return v.strip()


def checked_id(value):
    if not re.fullmatch(r"[0-9]{1,18}", str(value)):
        abort(400, "IDの形式が不正です")
    return int(value)


def form_int(name, default=None):
    v = form_str(name)
    try:
        if len(v) > 18:
            abort(400, "数値が大きすぎます")
        return int(v) if v != "" else default
    except ValueError:
        return default


def form_bool(name):
    return request.forms.get(name) in ("1", "on", "true", "yes")


def parse_date(v):
    if not v:
        return None
    if isinstance(v, (dt.date, dt.datetime)):
        return v if isinstance(v, dt.date) and not isinstance(v, dt.datetime) else v.date()
    v = str(v).strip().replace("年", "-").replace("月", "-").replace("日", "").replace("/", "-").replace(".", "-")
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return dt.datetime.strptime(v, fmt).date()
        except ValueError:
            continue
    return None


def form_date(name):
    return parse_date(form_str(name))


def query_str(name, default=""):
    v = request.query.getunicode(name)
    return v.strip() if v else default


def paginate(query, per_page=50):
    try:
        page = max(int(request.query.get("page", 1)), 1)
    except ValueError:
        page = 1
    total = query.count()
    pages = max((total + per_page - 1) // per_page, 1)
    page = min(page, pages)
    items = list(query.paginate(page, per_page))
    return items, {"page": page, "pages": pages, "total": total}


def qs_with(**kw):
    """現在のクエリ文字列の一部だけ差し替えたURLを作る"""
    params = {k: request.query.getunicode(k) for k in request.query.keys()}
    for k, v in kw.items():
        if v is None:
            params.pop(k, None)
        else:
            params[k] = v
    from urllib.parse import urlencode
    return request.path + ("?" + urlencode(params) if params else "")


jenv.globals["qs_with"] = qs_with


def fiscal_year_of(d):
    sm = get_int("fiscal_start_month", 4)
    return d.year if d.month >= sm else d.year - 1


def fiscal_months(fy):
    sm = get_int("fiscal_start_month", 4)
    out = []
    y, m = fy, sm
    for _ in range(12):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return out


def month_range(ym):
    y, m = map(int, ym.split("-"))
    start = dt.date(y, m, 1)
    end = dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)
    return start, end


def add_months(d, n):
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    import calendar
    return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))
