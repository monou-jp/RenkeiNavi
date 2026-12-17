"""データモデル（peewee + SQLite）

方針:
- 患者情報は最小限（カルテID・氏名・カナ・性別・生年月日）だけ持つ。
- 制度に関わる値（返書期限日数・紹介率の算出式など）はすべてマスタ/設定で持ち、
  コードに数値を埋め込まない。算出式は版（適用期間）つきで履歴を残す。
"""
import datetime as dt
import json
import os

from peewee import (SqliteDatabase, Model, AutoField, CharField, TextField, IntegerField,
                    BooleanField, DateField, DateTimeField, ForeignKeyField, FloatField)

from .config import DATA_DIR as _DATA, DB_PATH

db = SqliteDatabase(None, pragmas={
    "journal_mode": "wal",
    "foreign_keys": 1,
    "busy_timeout": 5000,
})


def init_db(path=None):
    path = path or DB_PATH
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    db.init(path)
    db.connect(reuse_if_open=True)
    db.create_tables(ALL_MODELS, safe=True)
    return db


def now():
    return dt.datetime.now().replace(microsecond=0)


class Base(Model):
    class Meta:
        database = db


# ---------------------------------------------------------------- 設定・ユーザー
class Setting(Base):
    key = CharField(primary_key=True)
    value = TextField(default="")


class User(Base):
    id = AutoField()
    username = CharField(unique=True)
    display_name = CharField()
    role = CharField(default="staff")  # roles は auth.ROLES 参照
    password_hash = CharField()
    department = CharField(default="")
    active = BooleanField(default=True)
    failed_count = IntegerField(default=0)
    locked_until = DateTimeField(null=True)
    must_change_pw = BooleanField(default=False)
    last_login = DateTimeField(null=True)
    created_at = DateTimeField(default=now)


class Session(Base):
    sid = CharField(primary_key=True)
    user = ForeignKeyField(User, on_delete="CASCADE")
    csrf = CharField()
    created_at = DateTimeField(default=now)
    last_seen = DateTimeField(default=now)
    ip = CharField(default="")


class AuditLog(Base):
    id = AutoField()
    ts = DateTimeField(default=now, index=True)
    user_id = IntegerField(null=True)
    username = CharField(default="")
    action = CharField()        # login/logout/view/create/update/delete/export/import/print/backup ...
    target = CharField(default="")   # referral/patient/facility ...
    target_id = CharField(default="")
    detail = TextField(default="")
    ip = CharField(default="")
    patient_related = BooleanField(default=False, index=True)


class Notification(Base):
    id = AutoField()
    user = ForeignKeyField(User, on_delete="CASCADE")
    created_at = DateTimeField(default=now)
    message = TextField()
    link = CharField(default="")
    read = BooleanField(default=False)


# ---------------------------------------------------------------- 院内マスタ
class Department(Base):
    id = AutoField()
    name = CharField(unique=True)
    code = CharField(default="")
    sort = IntegerField(default=0)
    active = BooleanField(default=True)


class Physician(Base):
    """院内医師（返書の担当医）。ログインユーザーと紐づけると「わたしの返書」が使える"""
    id = AutoField()
    name = CharField()
    kana = CharField(default="")
    department = ForeignKeyField(Department, null=True, on_delete="SET NULL")
    user = ForeignKeyField(User, null=True, on_delete="SET NULL")
    code = CharField(default="")   # 電子カルテ側の医師コード（CSV取込の照合用）
    active = BooleanField(default=True)

    @property
    def label(self):
        return f"{self.name}（{self.department.name}）" if self.department_id else self.name


class ReplyStage(Base):
    """返書の段階（来院報告・経過報告・最終報告など）と標準期限"""
    id = AutoField()
    name = CharField(unique=True)
    due_days = IntegerField(default=14)
    base = CharField(default="visit")  # visit=受診日起算 / received=受付日起算 / manual=手入力
    auto_create = BooleanField(default=False)  # 受診済になったとき自動で返書予定を作る
    sort = IntegerField(default=0)
    active = BooleanField(default=True)


class ChoiceItem(Base):
    """汎用の選択肢マスタ（施設種別・紹介経路・未受診理由・逆紹介理由・送付方法など）"""
    id = AutoField()
    category = CharField(index=True)
    label = CharField()
    sort = IntegerField(default=0)
    active = BooleanField(default=True)


# ---------------------------------------------------------------- 連携先台帳
class Facility(Base):
    id = AutoField()
    code = CharField(default="", index=True)   # 医療機関コード等（任意）
    name = CharField(index=True)
    kana = CharField(default="")
    kind = CharField(default="診療所")
    postal = CharField(default="")
    address = CharField(default="")
    area = CharField(default="", index=True)    # 地域（市区町村・圏域など）
    phone = CharField(default="")
    fax = CharField(default="")
    email = CharField(default="")
    representative = CharField(default="")      # 院長・管理者
    departments = CharField(default="")         # 標榜科（自由記述）
    is_registered = BooleanField(default=False)  # 連携登録医療機関
    registered_date = DateField(null=True)
    status = CharField(default="active")        # active / closed / succeeded / suspended
    successor = ForeignKeyField("self", null=True, on_delete="SET NULL", backref="predecessors")
    send_dm = BooleanField(default=True)        # 案内送付対象
    notes = TextField(default="")
    created_at = DateTimeField(default=now)
    updated_at = DateTimeField(default=now)

    STATUS_LABELS = {"active": "運営中", "closed": "閉院", "succeeded": "承継済", "suspended": "休止"}

    @property
    def status_label(self):
        return self.STATUS_LABELS.get(self.status, self.status)


class FacilityDoctor(Base):
    id = AutoField()
    facility = ForeignKeyField(Facility, backref="doctors", on_delete="CASCADE")
    name = CharField()
    kana = CharField(default="")
    department = CharField(default="")
    is_registered = BooleanField(default=False)  # 連携登録医
    active = BooleanField(default=True)
    note = CharField(default="")


class FacilityHistory(Base):
    """閉院・承継・医師交代・移転・名称変更などの変更履歴"""
    id = AutoField()
    facility = ForeignKeyField(Facility, backref="histories", on_delete="CASCADE")
    date = DateField()
    kind = CharField()
    description = TextField(default="")
    created_by = CharField(default="")
    created_at = DateTimeField(default=now)


class ContactLog(Base):
    """訪問・挨拶回り・面談・電話などの記録"""
    id = AutoField()
    facility = ForeignKeyField(Facility, backref="contacts", on_delete="CASCADE")
    date = DateField()
    kind = CharField(default="訪問")
    staff = CharField(default="")
    attendees = CharField(default="")
    summary = TextField(default="")
    next_action = CharField(default="")
    next_date = DateField(null=True)
    created_at = DateTimeField(default=now)


# ---------------------------------------------------------------- 患者・紹介・返書
class Patient(Base):
    id = AutoField()
    patient_no = CharField(index=True)  # カルテID
    name = CharField(default="")
    kana = CharField(default="")
    sex = CharField(default="")
    birthdate = DateField(null=True)
    created_at = DateTimeField(default=now)

    def age(self, on=None):
        if not self.birthdate:
            return None
        on = on or dt.date.today()
        b = self.birthdate
        return on.year - b.year - ((on.month, on.day) < (b.month, b.day))


class Referral(Base):
    """紹介（前方連携）"""
    id = AutoField()
    received_date = DateField(index=True)
    route = CharField(default="FAX予約")
    facility = ForeignKeyField(Facility, null=True, backref="referrals", on_delete="SET NULL")
    facility_doctor = CharField(default="")
    patient = ForeignKeyField(Patient, null=True, backref="referrals", on_delete="SET NULL")
    department = ForeignKeyField(Department, null=True, on_delete="SET NULL")
    physician = ForeignKeyField(Physician, null=True, on_delete="SET NULL")
    purpose = CharField(default="")          # 紹介目的（精査・手術・入院 等）
    appointment_date = DateField(null=True, index=True)
    appointment_time = CharField(default="")
    status = CharField(default="booked", index=True)  # booked/visited/no_show/cancelled
    visit_date = DateField(null=True, index=True)
    is_first_visit = BooleanField(default=True)
    is_emergency = BooleanField(default=False)
    admitted = BooleanField(default=False)
    discharge_date = DateField(null=True)
    no_show_reason = CharField(default="")
    no_show_followup = TextField(default="")   # 未受診時の紹介元への連絡など
    fax_confirm_sent = DateField(null=True)    # FAX予約の予約確定票返信日
    note = TextField(default="")
    source = CharField(default="manual")       # manual / csv
    import_key = CharField(default="", index=True)
    created_by = CharField(default="")
    created_at = DateTimeField(default=now)
    updated_at = DateTimeField(default=now)

    STATUS_LABELS = {"booked": "予約済", "visited": "受診済", "no_show": "未受診", "cancelled": "取消"}

    @property
    def status_label(self):
        return self.STATUS_LABELS.get(self.status, self.status)


class ReplyLetter(Base):
    """返書（来院報告・経過報告・最終報告 …）"""
    id = AutoField()
    referral = ForeignKeyField(Referral, backref="replies", on_delete="CASCADE")
    stage = ForeignKeyField(ReplyStage, on_delete="RESTRICT")
    physician = ForeignKeyField(Physician, null=True, on_delete="SET NULL")
    due_date = DateField(null=True, index=True)
    status = CharField(default="pending", index=True)  # pending/written/sent/not_needed
    written_date = DateField(null=True)
    sent_date = DateField(null=True)
    sent_method = CharField(default="")
    sent_by = CharField(default="")
    remind_count = IntegerField(default=0)
    last_reminded = DateField(null=True)
    note = TextField(default="")
    created_at = DateTimeField(default=now)

    STATUS_LABELS = {"pending": "未作成", "written": "作成済・未送付", "sent": "送付済", "not_needed": "不要"}

    @property
    def status_label(self):
        return self.STATUS_LABELS.get(self.status, self.status)

    def is_open(self):
        return self.status in ("pending", "written")

    def overdue_days(self, today=None):
        today = today or dt.date.today()
        if self.is_open() and self.due_date and self.due_date < today:
            return (today - self.due_date).days
        return 0


class ReminderLog(Base):
    """督促の記録"""
    id = AutoField()
    reply = ForeignKeyField(ReplyLetter, backref="reminders", on_delete="CASCADE")
    date = DateTimeField(default=now)
    method = CharField(default="院内通知")
    by_user = CharField(default="")
    note = CharField(default="")


class ReverseReferral(Base):
    """逆紹介（後方連携）"""
    id = AutoField()
    date = DateField(index=True)
    patient = ForeignKeyField(Patient, null=True, backref="reverses", on_delete="SET NULL")
    department = ForeignKeyField(Department, null=True, on_delete="SET NULL")
    physician = ForeignKeyField(Physician, null=True, on_delete="SET NULL")
    facility = ForeignKeyField(Facility, null=True, backref="reverses", on_delete="SET NULL")
    facility_doctor = CharField(default="")
    reason = CharField(default="")
    origin_referral = ForeignKeyField(Referral, null=True, on_delete="SET NULL")  # 元の紹介へ戻す場合
    letter_sent_date = DateField(null=True)
    letter_method = CharField(default="")
    report_status = CharField(default="waiting")  # waiting/received/not_needed
    report_received_date = DateField(null=True)
    note = TextField(default="")
    source = CharField(default="manual")
    import_key = CharField(default="", index=True)
    created_by = CharField(default="")
    created_at = DateTimeField(default=now)

    REPORT_LABELS = {"waiting": "受診報告待ち", "received": "受診報告受領", "not_needed": "報告不要"}

    @property
    def report_label(self):
        return self.REPORT_LABELS.get(self.report_status, self.report_status)


class DischargeContact(Base):
    """ケアマネジャー・介護施設等との退院前連絡"""
    id = AutoField()
    date = DateField(index=True)
    patient = ForeignKeyField(Patient, null=True, on_delete="SET NULL")
    facility = ForeignKeyField(Facility, null=True, on_delete="SET NULL")
    contact_person = CharField(default="")   # ケアマネ氏名など
    kind = CharField(default="電話")
    ward = CharField(default="")
    planned_discharge = DateField(null=True)
    summary = TextField(default="")
    next_action = CharField(default="")
    staff = CharField(default="")
    created_at = DateTimeField(default=now)


# ---------------------------------------------------------------- 連携会・研修会
class LiaisonEvent(Base):
    id = AutoField()
    name = CharField()
    date = DateField(null=True)
    venue = CharField(default="")
    description = TextField(default="")
    created_at = DateTimeField(default=now)


class EventInvite(Base):
    id = AutoField()
    event = ForeignKeyField(LiaisonEvent, backref="invites", on_delete="CASCADE")
    facility = ForeignKeyField(Facility, on_delete="CASCADE")
    addressee = CharField(default="")
    sent = BooleanField(default=False)
    attendance = CharField(default="")  # 出席/欠席/未回答
    attendees = IntegerField(default=0)


# ---------------------------------------------------------------- 集計定義（版つき）
class StatVariable(Base):
    """算出式で使える変数。auto=システムが自動集計 / manual=月ごとに手入力（医事課の初診患者数など）"""
    id = AutoField()
    key = CharField(unique=True)
    label = CharField()
    kind = CharField(default="manual")  # auto/manual
    description = TextField(default="")
    sort = IntegerField(default=0)


class MonthlyFigure(Base):
    ym = CharField(index=True)  # "2026-04"
    variable = CharField()
    value = FloatField(default=0)

    class Meta:
        indexes = ((("ym", "variable"), True),)


class RateDefinition(Base):
    id = AutoField()
    code = CharField(unique=True)
    name = CharField()
    unit = CharField(default="%")
    active = BooleanField(default=True)
    sort = IntegerField(default=0)


class RateVersion(Base):
    id = AutoField()
    definition = ForeignKeyField(RateDefinition, backref="versions", on_delete="CASCADE")
    valid_from = DateField()
    valid_to = DateField(null=True)
    numerator = CharField()
    denominator = CharField()
    multiplier = FloatField(default=100)
    source_note = TextField(default="")  # 根拠（通知名・版など）。サンプルの場合はその旨
    is_sample = BooleanField(default=True)
    created_by = CharField(default="")
    created_at = DateTimeField(default=now)


# ---------------------------------------------------------------- CSV マッピング
class CsvMapping(Base):
    id = AutoField()
    name = CharField()
    target = CharField()  # referral / reverse / facility / patient
    encoding = CharField(default="cp932")
    date_format = CharField(default="%Y/%m/%d")
    mapping = TextField(default="{}")  # {"項目キー": "CSV列名"}
    value_map = TextField(default="{}")  # {"項目キー": {"CSV値": "システム値"}}
    key_columns = CharField(default="")  # 重複判定に使う項目（カンマ区切り）
    note = TextField(default="")

    def mapping_dict(self):
        try:
            return json.loads(self.mapping or "{}")
        except ValueError:
            return {}

    def value_map_dict(self):
        try:
            return json.loads(self.value_map or "{}")
        except ValueError:
            return {}


ALL_MODELS = [Setting, User, Session, AuditLog, Notification, Department, Physician, ReplyStage,
              ChoiceItem, Facility, FacilityDoctor, FacilityHistory, ContactLog, Patient, Referral,
              ReplyLetter, ReminderLog, ReverseReferral, DischargeContact, LiaisonEvent, EventInvite,
              StatVariable, MonthlyFigure, RateDefinition, RateVersion, CsvMapping]
