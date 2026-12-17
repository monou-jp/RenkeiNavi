"""全画面のスモークテスト（デモデータで各役割ログイン → 主要画面のGET/POST）

    python tests/smoke_test.py
"""
import io
import os
import re
import sys
import threading
import http.cookiejar
import urllib.parse
import urllib.request
from wsgiref.simple_server import make_server, WSGIRequestHandler

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tempfile
import atexit
sandbox = tempfile.TemporaryDirectory()
os.environ.update(RENKEI_DATA=sandbox.name, RENKEI_DB=os.path.join(sandbox.name, "test.db"),
                  RENKEI_BACKUP_DIR=os.path.join(sandbox.name, "backups"),
                  RENKEI_SECURE_COOKIE="0", RENKEI_DEMO="0")

from renkei import create_app  # noqa
from renkei.demo import load_demo  # noqa

app = create_app()


class Q(WSGIRequestHandler):
    def log_message(self, *a):
        pass


srv = make_server("127.0.0.1", 0, app, handler_class=Q)
PORT = srv.server_port
threading.Thread(target=srv.serve_forever, daemon=True).start()
@atexit.register
def cleanup():
    from renkei.models import db
    srv.shutdown()
    srv.server_close()
    db.close()
    sandbox.cleanup()


BASE = f"http://127.0.0.1:{PORT}"
fails = []


class NoRedirect(urllib.request.HTTPRedirectHandler):
    pass


def client():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj)), cj


def req(op, path, data=None, expect=200, files=None):
    url = BASE + path
    body, headers = None, {}
    if files:
        boundary = "----rn" + os.urandom(6).hex()
        parts = []
        for k, v in (data or {}).items():
            for vv in (v if isinstance(v, list) else [v]):
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{vv}\r\n'.encode())
        for k, (fn, content) in files.items():
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\nContent-Type: text/csv\r\n\r\n'.encode() + content + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        body = b"".join(parts)
        headers["Content-Type"] = "multipart/form-data; boundary=" + boundary
    elif data is not None:
        body = urllib.parse.urlencode(data, doseq=True).encode()
    r = urllib.request.Request(url, data=body, headers=headers)
    try:
        resp = op.open(r)
        code, text = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        code, text = e.code, e.read()
    try:
        t = text.decode("utf-8")
    except UnicodeDecodeError:
        t = text.decode("cp932", errors="replace")
    if code != expect or "Traceback" in t or "Critical error" in t:
        fails.append((path, code, t[:600]))
        print("FAIL", path, code, re.sub(r"\s+", " ", t[:400]))
    return t


def form_token(op, path="/login"):
    return re.search(r'name="csrf" content="([^"]+)"', req(op, path)).group(1)


def login(user):
    op, cj = client()
    req(op, "/login", {"_csrf": form_token(op), "username": user, "password": "demo1234"})
    t = req(op, "/")
    csrf = re.search(r'name="csrf" content="([^"]+)"', t).group(1)
    return op, csrf


# 初回設定と通常DBの保護
first, _ = client()
req(first, "/setup", {"username": "first"}, expect=403)
req(first, "/setup", {"_csrf": form_token(first, "/setup"), "username": "first",
                      "display_name": "管理者", "hospital_name": "テスト", "password": "setup1234"})
from renkei.models import User
assert User.get(User.username == "first").role == "admin"
try:
    load_demo()
except ValueError:
    assert User.get(User.username == "first").role == "admin"
else:
    raise AssertionError("通常DBが消去された")
User.delete().execute()
load_demo()

# ---- 管理者で全画面
op, csrf = login("admin")
from renkei.models import Referral, ReplyLetter, ReverseReferral, Facility, LiaisonEvent, DischargeContact
rid = Referral.select().where(Referral.status == "visited").first().id
booked = Referral.select().where(Referral.status == "booked").first().id
vid = ReverseReferral.select().first().id
fid = Facility.select().first().id
eid = LiaisonEvent.select().first().id
did = DischargeContact.select().first().id
pages = ["/", "/referrals", "/referrals?f=unconfirmed", "/referrals?q=%E3%82%84%E3%81%BE&status=visited", f"/referrals/{rid}",
         f"/referrals/{rid}/edit", "/referrals/new", "/replies", "/replies?f=overdue", "/replies?f=sent", "/replies?f=all&physician=none",
         "/replies/print?f=overdue", "/replies/sentbook", "/reverses", "/reverses?report=waiting", f"/reverses/{vid}",
         f"/reverses/{vid}/edit", "/reverses/new", f"/reverses/new?referral={rid}", "/discharge", "/discharge/new", f"/discharge/{did}",
         "/facilities", "/facilities?status=all&q=%E3%81%99%E3%81%9A%E3%81%8D", "/facilities/new", f"/facilities/{fid}",
         f"/facilities/{fid}?tab=cases", f"/facilities/{fid}?tab=contacts", f"/facilities/{fid}?tab=doctors",
         f"/facilities/{fid}?tab=history", f"/facilities/{fid}/edit", "/contacts", "/stats", "/stats?fy=2025", "/stats/input",
         "/analysis", "/analysis?axis=area", "/analysis?axis=department", "/analysis?axis=kind", "/relations",
         "/relations?print=1", "/reports/annual", "/reports/annual?fy=2025", "/support", f"/support/events/{eid}",
         f"/support/labels?event={eid}", "/support/labels?kinds=%E8%A8%BA%E7%99%82%E6%89%80", f"/support/list?event={eid}",
         f"/support/fax/{fid}", "/csv", "/masters", "/masters?tab=phys", "/masters?tab=stages", "/masters?tab=choices",
         "/masters?tab=vars", "/masters?tab=rates", "/admin/users", "/admin/users/new", "/admin/users/1", "/admin/settings",
         "/admin/audit", "/admin/audit?patient=1", "/admin/backup", "/notifications", "/account/password",
         "/facilities/search.json?q=%E3%81%95", "/healthz"]
for pth in pages:
    req(op, pth)
for k in ["facilities", "referrals", "reverses", "replies", "monthly", "ranking", "addresses", "contacts", "audit"]:
    req(op, f"/csv/export/{k}")

# ---- POST 系
req(op, "/referrals/new", {"_csrf": csrf, "received_date": "2026-10-19", "route": "FAX予約", "facility_id": str(fid),
                           "patient_no": "999001", "patient_name": "テスト 患者", "department": "1", "physician": "1",
                           "appointment_date": "2026-10-21", "status": "booked", "is_first_visit": "1"})
newid = Referral.select().order_by(Referral.id.desc()).first().id
req(op, f"/referrals/{newid}/status", {"_csrf": csrf, "status": "visited", "visit_date": "2026-10-19", "is_first_visit": "1"})
assert ReplyLetter.select().where(ReplyLetter.referral == newid).count() == 1, "来院報告が自動作成されていない"
rl = ReplyLetter.select().where(ReplyLetter.referral == newid).first()
req(op, f"/replies/{rl.id}", {"_csrf": csrf, "action": "written"})
req(op, f"/replies/{rl.id}", {"_csrf": csrf, "action": "sent", "sent_date": "2026-10-20", "sent_method": "FAX"})
assert ReplyLetter.get_by_id(rl.id).status == "sent"
req(op, f"/referrals/{newid}/replies", {"_csrf": csrf, "stage": "2"})
ids = [str(r.id) for r in ReplyLetter.select().where(ReplyLetter.status == "pending").limit(3)]
req(op, "/replies/bulk", {"_csrf": csrf, "ids": ids, "action": "remind", "message": "よろしくお願いします"})
req(op, f"/referrals/{booked}/status", {"_csrf": csrf, "status": "no_show", "no_show_reason": "連絡なし", "no_show_followup": "FAX報告"})
req(op, "/reverses/new", {"_csrf": csrf, "date": "2026-10-19", "facility_id_label": Facility.get_by_id(fid).name, "patient_no": "999001", "report_status": "waiting"})
nv = ReverseReferral.select().order_by(ReverseReferral.id.desc()).first()
assert nv.facility_id == fid, "名称から連携先が照合されていない"
req(op, f"/reverses/{nv.id}/quick", {"_csrf": csrf, "action": "report", "date": "2026-10-20"})
req(op, "/discharge/new", {"_csrf": csrf, "date": "2026-10-19", "patient_no": "999001", "kind": "電話", "summary": "テスト"})
req(op, "/facilities/new", {"_csrf": csrf, "name": "テスト内科医院", "kind": "診療所", "area": "篠丘市", "send_dm": "1"})
tf = Facility.get(Facility.name == "テスト内科医院")
req(op, f"/facilities/{tf.id}/edit", {"_csrf": csrf, "name": "テスト内科クリニック", "kind": "診療所", "representative": "新院長"})
req(op, f"/facilities/{tf.id}/doctors", {"_csrf": csrf, "name": "試験 医師", "department": "内科"})
req(op, f"/facilities/{tf.id}/history", {"_csrf": csrf, "kind": "閉院", "date": "2026-10-01", "description": "閉院"})
assert Facility.get_by_id(tf.id).status == "closed"
req(op, f"/facilities/{fid}/contacts", {"_csrf": csrf, "date": "2026-10-19", "kind": "訪問", "summary": "テスト訪問"})
req(op, "/stats/input?fy=2026", {"_csrf": csrf, "2026-04__first_visit": "1000"})
req(op, "/masters/rates", {"_csrf": csrf, "action": "add_version", "def_id": "1", "valid_from": "2026-06-01",
                           "numerator": "ref_first", "denominator": "first_visit - emergency_first", "multiplier": "100", "is_sample": "1"})
req(op, "/masters/rates", {"_csrf": csrf, "action": "add_version", "def_id": "1", "valid_from": "2026-06-01",
                           "numerator": "import os", "denominator": "1"})
req(op, "/stats")
req(op, "/masters/dept", {"_csrf": csrf, "action": "add", "name": "総合診療科"})
req(op, "/support/events", {"_csrf": csrf, "name": "テスト連携会", "date": "2026-12-01"})
ne = LiaisonEvent.select().order_by(LiaisonEvent.id.desc()).first()
req(op, f"/support/events/{ne.id}", {"_csrf": csrf, "action": "add", "kinds": ["診療所"], "area": "篠丘市"})
req(op, f"/support/fax/{fid}", {"_csrf": csrf, "to_name": "x", "pages": "2", "doc": ["返書 1枚", "検査結果 2枚", ""], "subject": "s"})
req(op, "/admin/settings", {"_csrf": csrf, "hospital_name": "テスト病院", "fiscal_start_month": "4", "api_action": "issue"})
req(op, "/admin/backup", {"_csrf": csrf, "action": "create"})
# CSRF なしは拒否
req(op, "/admin/backup", {"action": "create"}, expect=403)

# ---- CSV取込（連携先 → 紹介）
fac_csv = "名称,カナ,種別,地域,電話,FAX\nCSV新規クリニック,シーエスブイ,診療所,北川町,0795-1,0795-2\n".encode("cp932")
t = req(op, "/csv/import/upload", {"_csrf": csrf, "target": "facility", "encoding": "auto"}, files={"file": ("f.csv", fac_csv)})
tok = re.search(r"/csv/import/([0-9a-f]{24})", t) or re.search(r'action="/csv/import/([0-9a-f]{24})', t)
from renkei.routes_csv import TMP_DIR
toks = sorted(os.listdir(TMP_DIR), key=lambda f: os.path.getmtime(os.path.join(TMP_DIR, f)))
tok = toks[-1].split(".")[0]
form = {"_csrf": csrf, "action": "commit", "map_name": "名称", "map_kana": "カナ", "map_kind": "種別", "map_area": "地域", "map_phone": "電話", "map_fax": "FAX"}
req(op, f"/csv/import/{tok}", form)
assert Facility.select().where(Facility.name == "CSV新規クリニック").exists(), "連携先CSV取込失敗"
ref_csv = ("受付日,患者ID,患者氏名,紹介元医療機関,診療科,担当医,受診日,初再診\n"
           "2026/10/01,888001,取込 太郎,CSV新規クリニック,内科,青木 誠,2026/10/05,初診\n"
           "R8.10.02,888002,取込 花子,存在しない医院,整形外科,,,\n"
           "2026/13/40,888003,エラー 行,,,,,\n").encode("cp932")
req(op, "/csv/import/upload", {"_csrf": csrf, "target": "referral", "mapping_id": "1"}, files={"file": ("r.csv", ref_csv)})
toks = sorted([f for f in os.listdir(TMP_DIR) if f.endswith(".json")], key=lambda f: os.path.getmtime(os.path.join(TMP_DIR, f)))
tok = toks[-1].split(".")[0]
t = req(op, f"/csv/import/{tok}")
assert "エラーのある行：1行" in t, "エラー行検出"
t = req(op, f"/csv/import/{tok}", {"_csrf": csrf, "action": "commit", "skip_errors": "1", "map_received_date": "受付日",
                                     "map_patient_no": "患者ID", "map_patient_name": "患者氏名", "map_facility_name": "紹介元医療機関",
                                     "map_department": "診療科", "map_physician": "担当医", "map_visit_date": "受診日",
                                     "map_is_first_visit": "初再診", "key_columns": "patient_no,received_date",
                                     "value_map": '{"is_first_visit": {"初診": "1", "再診": "0"}}'})
assert "存在しない医院" in t, "未照合の連携先が表示されていない"
r1 = Referral.select().join(Referral.patient.rel_model, on=Referral.patient).where(Referral.patient.rel_model.patient_no == "888001").first()
assert r1 and r1.status == "visited" and r1.facility.name == "CSV新規クリニック" and r1.physician.name == "青木 誠"
assert r1.replies.count() == 1

# ---- 役割ごとの権限
op2, c2 = login("doctor")
t = req(op2, "/my/replies")
req(op2, "/referrals", expect=403)
req(op2, "/stats", expect=403)
req(op2, "/admin/users", expect=403)
from renkei.models import Physician
mine = ReplyLetter.select().where((ReplyLetter.physician == Physician.get(Physician.name == "大野 健太")) & (ReplyLetter.status == "pending")).first()
other = ReplyLetter.select().where((ReplyLetter.physician != Physician.get(Physician.name == "大野 健太")) & (ReplyLetter.status == "pending")).first()
if mine:
    req(op2, f"/replies/{mine.id}", {"_csrf": c2, "action": "written"})
    assert ReplyLetter.get_by_id(mine.id).status == "written"
if other:
    req(op2, f"/replies/{other.id}", {"_csrf": c2, "action": "written"}, expect=403)

op3, c3 = login("iji")
t = req(op3, "/referrals")
assert "＊" in t, "医事課で患者名がマスクされていない"
req(op3, "/stats/input")
req(op3, "/referrals/new", expect=403)
op4, c4 = login("etsuran")
req(op4, "/stats")
req(op4, "/referrals", expect=403)
req(op4, "/csv/export/referrals", expect=403)
op5, c5 = login("kanri")
req(op5, "/referrals")
req(op5, "/reports/annual")
op6, c6 = login("renkei")
req(op6, "/masters", expect=403)

# 連携先経由でも一覧権限が必要
for restricted in (op2, op4):
    req(restricted, f"/facilities/{fid}?tab=cases", expect=403)
    assert "?tab=cases" not in req(restricted, f"/facilities/{fid}")
req(op3, f"/facilities/{fid}?tab=cases")
req(op, "/support/labels?skip=12", expect=400)
req(op, "/support/labels/layout", {"_csrf": csrf, "label_top_mm": "NaN"}, expect=400)
req(op, "/replies?physician=invalid", expect=400)
req(op, f"/reverses/{nv.id}/quick", {"_csrf": csrf, "action": "letter", "method": "FAX"})
assert ReverseReferral.get_by_id(nv.id).letter_method == "FAX"

# 新規アカウントは初回変更を強制し、管理者の再設定でセッションを破棄
account = {"_csrf": csrf, "username": "tempstaff", "display_name": "試験", "role": "staff",
           "password": "demo1234", "active": "1"}
req(op, "/admin/users/new", account)
uid = User.get(User.username == "tempstaff").id
temp, token = login("tempstaff")
assert 'name="current"' in req(temp, "/referrals")
req(temp, "/account/password", {"_csrf": token, "current": "demo1234", "new": "newpass123", "new2": "newpass123"})
assert 'name="current"' not in req(temp, "/referrals")
req(op, f"/admin/users/{uid}", dict(account, password="resetpassword123"))
assert 'name="password"' in req(temp, "/")
account.update(username="temp2", physician_id=str(mine.physician_id))
req(op, "/admin/users/new", account, expect=409)
assert not User.select().where(User.username == "temp2").exists()

# 返書状態と権限
assert mine is not None
req(op, f"/replies/{mine.id}", {"_csrf": csrf, "action": "sent"})
req(op2, f"/replies/{mine.id}", {"_csrf": c2, "action": "written"}, expect=409)
req(op2, f"/replies/{mine.id}", {"_csrf": c2, "action": "edit"}, expect=403)
req(op6, f"/replies/{mine.id}/delete", {"_csrf": c6}, expect=403)
req(op6, f"/replies/{mine.id}", {"_csrf": c6, "action": "reopen"}, expect=403)
assert ReplyLetter.get_by_id(mine.id).status == "sent"
req(op, f"/replies/{mine.id}", {"_csrf": csrf, "action": "reopen"})
reopened = ReplyLetter.get_by_id(mine.id)
Physician.update(active=False).where(Physician.id == reopened.physician_id).execute()
req(op2, f"/replies/{mine.id}", {"_csrf": c2, "action": "written"}, expect=403)
assert f'action="/replies/{mine.id}"' not in req(op2, "/my/replies")
Physician.update(active=True).where(Physician.id == reopened.physician_id).execute()
assert reopened.status == "pending" and not any((reopened.sent_date, reopened.written_date, reopened.sent_by))

# 異なる患者の紹介と逆紹介を紐付けない
from renkei.models import EventInvite, MonthlyFigure, Patient, RateDefinition, RateVersion
req(op, "/reverses/new", {"_csrf": csrf, "patient_no": "wrong-link", "origin_referral": newid}, expect=400)
assert not Patient.select().where(Patient.patient_no == "wrong-link").exists()
req(op, f"/referrals/{newid}/edit", {"_csrf": csrf, "patient_no": ""}, expect=400)
assert Referral.get_by_id(newid).patient.patient_no == "999001"

# 施設統合時に出欠履歴と承継先を維持
src = Facility.create(name="統合前")
dst = Facility.create(name="統合後", code=str(fid))
prior = Facility.create(name="前身", successor=src)
invite = EventInvite.create(event=ne, facility=src, sent=True, attendance="出席", attendees=2)
req(op, "/facilities/merge", {"_csrf": csrf, "from_id": src.id, "into_id": dst.id})
assert EventInvite.get_by_id(invite.id).facility_id == dst.id
assert Facility.get_by_id(prior.id).successor_id == dst.id
from renkei.services import find_facility
assert find_facility(str(fid)).id == dst.id

# 入力のない月があっても自動集計の件数は残す
from renkei.stats import period_total_rates, period_table
req(op3, "/stats/input?fy=2034", {"_csrf": c3, "2034-04__first_visit": "100"})
req(op3, "/stats/input?fy=2034", {"_csrf": c3, "2034-05__first_visit": "200"})
req(op3, "/stats/input?fy=2034", {"_csrf": c3, "2034-04__first_visit": "1",
                                  "2034-05__first_visit": "NaN"}, expect=400)
months = ["2034-04", "2034-05", "2034-06"]
_, rows = period_table(months)
assert [r["vars"]["first_visit"] for r in rows] == [100, 200, None]
assert rows[0]["rates"][0]["value"] is None
rows[2]["vars"]["ref_received"] = 7
assert period_total_rates(months, rows)[1]["ref_received"] == 7
for start, numerator in [("2034-04-01", "1"), ("2034-05-01", "2")]:
    form = {"_csrf": csrf, "action": "add_version", "def_id": "1", "valid_from": start,
            "numerator": numerator, "denominator": "first_visit", "multiplier": "100"}
    req(op, "/masters/rates", form)
    req(op, "/masters/rates", form, expect=400)
_, rows = period_table(months)
assert period_total_rates(months, rows)[0][0]["value"] == 1.0
req(op, "/csv/export/monthly?fy=bad", expect=400)
from renkei.routes_csv import read_csv_bytes
for blob, enc in [(b"a,a\n1,2", "auto"), (b"abc", "invalid"), (b'a\n"bad', "auto")]:
    try:
        read_csv_bytes(blob, enc)
    except ValueError:
        pass
    else:
        raise AssertionError("不正なCSVを受け付けました")

# API
from renkei.core import get_setting
tokn = get_setting("api_token")
api = urllib.request.build_opener()
req(api, f"/api/v1/stats/monthly?token={tokn}", expect=401)
api.addheaders = [("Authorization", f"Bearer {tokn}")]
req(api, "/api/v1/stats/monthly")
req(api, "/api/v1/stats/monthly?fy=bad", expect=400)
req(op, "/admin/settings", {"_csrf": csrf, "fiscal_start_month": "13"}, expect=400)
req(op3, "/csv/export/referrals", expect=403)
req(op3, "/csv/import/upload", {"_csrf": c3, "target": "referral"}, expect=403)
req(client()[0], "/login", {"username": "admin"}, expect=403)
from renkei.routes_csv import csv_cell
from renkei.core import local_path
assert csv_cell(" =1") == "' =1" and csv_cell(-1) == -1
assert not local_path("//external") and not local_path("/\\external")
req(urllib.request.build_opener(), "/api/v1/facilities?token=bad", expect=401)

# ログイン失敗ロック
opx, _ = client()
for _ in range(5):
    req(opx, "/login", {"_csrf": form_token(opx), "username": "etsuran", "password": "wrong"})
t = req(opx, "/login", {"_csrf": form_token(opx), "username": "etsuran", "password": "demo1234"})
assert "ロック" in t, "ロックされていない"

# 本人の変更で他の端末のセッションも無効化する
second, _ = login("renkei")
assert 'name="current"' in req(op6, "/account/password")
req(op6, "/account/password", {"_csrf": c6, "current": "demo1234",
                               "new": "test2026new", "new2": "test2026new"})
assert 'name="password"' in req(second, "/")
assert 'name="password"' not in req(op6, "/")

# バックアップ復元
from renkei import backup as bk
b = bk.list_backups()[0]["name"]
from pathlib import Path
unrelated = Path(bk.BACKUP_DIR, "unrelated.db")
unrelated.write_bytes(b"untouched")
req(op, "/admin/backup", {"_csrf": csrf, "action": "delete", "name": unrelated.name}, expect=404)
assert unrelated.read_bytes() == b"untouched"
bk.make_backup("auto")
bk.make_backup("auto")
assert bk.prune_backups(1) == 1 and bk.backup_path(b)
assert bk.validate_backup(unrelated)
assert bk.validate_backup(os.path.join(bk.BACKUP_DIR, b)) is None
req(op, "/admin/backup", {"_csrf": csrf, "action": "restore", "name": b})

from renkei.models import Session
assert not Session.select().exists()
assert get_setting("api_token") == ""
print("\nFAILS:", len(fails))
sys.exit(1 if fails else 0)
