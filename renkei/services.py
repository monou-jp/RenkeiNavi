"""業務ロジック（画面とCSV取込で共有）"""
import datetime as dt

from .models import (Patient, Facility, Department, Physician, ReplyStage, ReplyLetter, Referral, ReminderLog,
                     Notification, ChoiceItem, db, now)


def choices(category):
    return [c.label for c in ChoiceItem.select().where((ChoiceItem.category == category) & (ChoiceItem.active == True)).order_by(ChoiceItem.sort, ChoiceItem.id)]  # noqa


def departments():
    return list(Department.select().where(Department.active == True).order_by(Department.sort, Department.id))  # noqa


def physicians():
    return list(Physician.select().where(Physician.active == True).order_by(Physician.department, Physician.kana, Physician.name))  # noqa


def get_or_create_patient(patient_no, name="", kana="", sex="", birthdate=None):
    patient_no = (patient_no or "").strip()
    if not patient_no:
        return None
    p = Patient.get_or_none(Patient.patient_no == patient_no)
    if p:
        changed = False
        for attr, val in (("name", name), ("kana", kana), ("sex", sex), ("birthdate", birthdate)):
            if val and not getattr(p, attr):
                setattr(p, attr, val)
                changed = True
        if changed:
            p.save()
        return p
    return Patient.create(patient_no=patient_no, name=name or "", kana=kana or "", sex=sex or "", birthdate=birthdate)


def find_facility(name_or_id):
    """名称・医療機関コードのどれかで連携先を探す（CSV取込や入力補完のフォールバック）"""
    if not name_or_id:
        return None
    s = str(name_or_id).strip()
    f = Facility.get_or_none(Facility.name == s) or Facility.get_or_none((Facility.code == s) & (Facility.code != ""))
    if f:
        return f
    norm = s.replace(" ", "").replace("　", "")
    for f in Facility.select().where(Facility.name.contains(norm[:4])):
        if f.name.replace(" ", "").replace("　", "") == norm:
            return f
    return None


def find_department(name):
    if not name:
        return None
    return Department.get_or_none(Department.name == name.strip()) or Department.get_or_none((Department.code == name.strip()) & (Department.code != ""))


def find_physician(name):
    if not name:
        return None
    s = name.strip()
    return (Physician.get_or_none((Physician.code == s) & (Physician.code != "")) or Physician.get_or_none(Physician.name == s)
            or Physician.get_or_none(Physician.name == s.replace(" ", "").replace("　", "")))


def due_for(stage, referral, base_date=None):
    if base_date:
        return base_date + dt.timedelta(days=stage.due_days)
    if stage.base == "manual":
        return dt.date.today() + dt.timedelta(days=stage.due_days)
    if stage.base == "visit" and referral.visit_date:
        return referral.visit_date + dt.timedelta(days=stage.due_days)
    if stage.base == "received" and referral.received_date:
        return referral.received_date + dt.timedelta(days=stage.due_days)
    return None


def ensure_auto_replies(referral):
    """受診済になった紹介に、自動作成対象の返書予定を作る（既にあれば作らない）"""
    if referral.status != "visited":
        return []
    created = []
    for stage in ReplyStage.select().where((ReplyStage.auto_create == True) & (ReplyStage.active == True)):  # noqa
        exists = ReplyLetter.select().where((ReplyLetter.referral == referral) & (ReplyLetter.stage == stage)).exists()
        if exists:
            continue
        created.append(ReplyLetter.create(referral=referral, stage=stage, physician=referral.physician,
                                          due_date=due_for(stage, referral)))
    return created


def open_replies_query():
    return ReplyLetter.select().where(ReplyLetter.status.in_(["pending", "written"]))


def remind(replies, by_user, method="院内通知", message=""):
    """担当医に督促する。ログインユーザーと紐づいた医師には院内通知を送る"""
    by_doc = {}
    today = dt.date.today()
    with db.atomic():
        for r in replies:
            ReminderLog.create(reply=r, method=method, by_user=by_user.display_name, note=message[:200])
            r.remind_count += 1
            r.last_reminded = today
            r.save(only=[ReplyLetter.remind_count, ReplyLetter.last_reminded])
            if r.physician_id:
                by_doc.setdefault(r.physician_id, []).append(r)
        notified = 0
        for pid, rs in by_doc.items():
            ph = Physician.get_by_id(pid)
            if ph.active and ph.user_id and ph.user.active and method == "院内通知":
                overdue = sum(1 for r in rs if r.due_date and r.due_date < today)
                msg = f"返書の督促：{len(rs)}件（うち期限超過{overdue}件）。{message}".strip()
                Notification.create(user=ph.user_id, message=msg, link="/my/replies")
                notified += 1
    return notified


def referral_from_dict(d, user_name="", source="manual"):
    """CSV取込用：辞書から紹介を作る（必要な正規化済みの値を受け取る）"""
    patient = get_or_create_patient(d.get("patient_no"), d.get("patient_name", ""), d.get("patient_kana", ""),
                                    d.get("sex", ""), d.get("birthdate"))
    fac = find_facility(d.get("facility_name")) if d.get("facility_name") else None
    status = d.get("status") or ("visited" if d.get("visit_date") else "booked")
    r = Referral.create(
        received_date=d.get("received_date") or d.get("visit_date") or d.get("appointment_date") or dt.date.today(),
        route=d.get("route") or "",
        facility=fac,
        facility_doctor=d.get("facility_doctor", "") or "",
        patient=patient,
        department=find_department(d.get("department")),
        physician=find_physician(d.get("physician")),
        purpose=d.get("purpose", "") or "",
        appointment_date=d.get("appointment_date"),
        status=status,
        visit_date=d.get("visit_date"),
        is_first_visit=d.get("is_first_visit", True),
        is_emergency=d.get("is_emergency", False),
        note=(d.get("note", "") or "") + ("" if fac or not d.get("facility_name") else f"\n[取込時に連携先未照合] {d.get('facility_name')}"),
        source=source, import_key=d.get("import_key", ""), created_by=user_name,
    )
    ensure_auto_replies(r)
    return r
