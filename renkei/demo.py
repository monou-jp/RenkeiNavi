"""デモ用ダミーデータ（すべて架空。実在の医療機関・人物とは関係ありません）"""
import datetime as dt
import random

from .core import hash_password, set_setting, add_months
from .models import (db, ALL_MODELS, User, Department, Physician, Facility, FacilityDoctor, FacilityHistory, ContactLog,
                     Patient, Referral, ReplyLetter, ReplyStage, ReverseReferral, DischargeContact, LiaisonEvent,
                     EventInvite, MonthlyFigure, Notification, ReminderLog, AuditLog)
from .seed import seed_defaults
from .services import ensure_auto_replies

DEMO_PASSWORD = "demo1234"

SURNAMES = [("佐藤", "サトウ"), ("鈴木", "スズキ"), ("高橋", "タカハシ"), ("田中", "タナカ"), ("伊藤", "イトウ"), ("渡辺", "ワタナベ"),
            ("山本", "ヤマモト"), ("中村", "ナカムラ"), ("小林", "コバヤシ"), ("加藤", "カトウ"), ("吉田", "ヨシダ"), ("山田", "ヤマダ"),
            ("佐々木", "ササキ"), ("山口", "ヤマグチ"), ("松本", "マツモト"), ("井上", "イノウエ"), ("木村", "キムラ"), ("林", "ハヤシ"),
            ("清水", "シミズ"), ("森", "モリ"), ("池田", "イケダ"), ("橋本", "ハシモト"), ("石川", "イシカワ"), ("前田", "マエダ"),
            ("藤田", "フジタ"), ("岡田", "オカダ"), ("後藤", "ゴトウ"), ("長谷川", "ハセガワ"), ("村上", "ムラカミ"), ("近藤", "コンドウ"),
            ("坂本", "サカモト"), ("遠藤", "エンドウ"), ("西村", "ニシムラ"), ("福田", "フクダ"), ("太田", "オオタ"), ("三浦", "ミウラ")]
GIVEN_M = [("一郎", "イチロウ"), ("健太", "ケンタ"), ("誠", "マコト"), ("茂", "シゲル"), ("博", "ヒロシ"), ("隆", "タカシ"),
           ("勇", "イサム"), ("翔", "ショウ"), ("大輔", "ダイスケ"), ("正雄", "マサオ"), ("和夫", "カズオ"), ("修", "オサム")]
GIVEN_F = [("花子", "ハナコ"), ("幸子", "サチコ"), ("恵子", "ケイコ"), ("美咲", "ミサキ"), ("由美", "ユミ"), ("和子", "カズコ"),
           ("陽子", "ヨウコ"), ("真由美", "マユミ"), ("さくら", "サクラ"), ("久美子", "クミコ"), ("節子", "セツコ"), ("千代", "チヨ")]

AREAS = [("篠丘市", "669-23"), ("北川町", "669-24"), ("南原市", "669-31"), ("西谷村", "669-35"), ("東浜町", "669-41")]

FACILITIES = [
    # 名称, カナ, 種別, 地域index, 標榜, 重み（紹介の多さ）, パターン
    ("やまもと内科クリニック", "ヤマモトナイカクリニック", "診療所", 0, "内科・消化器内科", 9, "steady"),
    ("さくら整形外科", "サクラセイケイゲカ", "診療所", 0, "整形外科・リハビリテーション科", 8, "steady"),
    ("ひだまりファミリークリニック", "ヒダマリファミリークリニック", "診療所", 0, "内科・小児科", 7, "steady"),
    ("篠丘駅前こどもクリニック", "シノオカエキマエコドモクリニック", "診療所", 0, "小児科", 5, "steady"),
    ("いけだ眼科", "イケダガンカ", "診療所", 0, "眼科", 3, "steady"),
    ("もり耳鼻咽喉科", "モリジビインコウカ", "診療所", 0, "耳鼻咽喉科", 3, "dormant"),
    ("おかだ循環器内科", "オカダジュンカンキナイカ", "診療所", 0, "循環器内科", 6, "steady"),
    ("篠丘中央クリニック", "シノオカチュウオウクリニック", "診療所", 0, "内科・外科", 5, "steady"),
    ("北川診療所", "キタガワシンリョウジョ", "診療所", 1, "内科", 6, "steady"),
    ("きたがわ整形外科医院", "キタガワセイケイゲカイイン", "診療所", 1, "整形外科", 4, "dormant"),
    ("みどりの丘クリニック", "ミドリノオカクリニック", "診療所", 1, "内科・呼吸器内科", 4, "steady"),
    ("ふじた皮膚科", "フジタヒフカ", "診療所", 1, "皮膚科", 2, "steady"),
    ("南原こころとからだのクリニック", "ミナミハラココロトカラダノクリニック", "診療所", 2, "内科・心療内科", 3, "steady"),
    ("南原ハートクリニック", "ミナミハラハートクリニック", "診療所", 2, "循環器内科", 5, "new"),
    ("なかむら胃腸科", "ナカムライチョウカ", "診療所", 2, "消化器内科・肛門外科", 6, "steady"),
    ("はしもと泌尿器科", "ハシモトヒニョウキカ", "診療所", 2, "泌尿器科", 3, "steady"),
    ("すずき医院", "スズキイイン", "診療所", 2, "内科", 4, "closed"),
    ("すずき内科ファミリークリニック", "スズキナイカファミリークリニック", "診療所", 2, "内科", 4, "successor"),
    ("西谷村国保診療所", "ニシタニムラコクホシンリョウジョ", "診療所", 3, "内科・外科", 5, "steady"),
    ("にしたに歯科医院", "ニシタニシカイイン", "歯科診療所", 3, "歯科・口腔外科", 2, "steady"),
    ("東浜クリニック", "ヒガシハマクリニック", "診療所", 4, "内科・小児科", 5, "steady"),
    ("はまかぜ在宅クリニック", "ハマカゼザイタククリニック", "診療所", 4, "在宅医療", 4, "new"),
    ("ひがしはま整形外科", "ヒガシハマセイケイゲカ", "診療所", 4, "整形外科", 5, "steady"),
    ("篠丘レディースクリニック", "シノオカレディースクリニック", "診療所", 0, "産婦人科", 3, "steady"),
    ("南原市民病院", "ミナミハラシミンビョウイン", "病院", 2, "内科・外科ほか", 5, "steady"),
    ("北川リハビリテーション病院", "キタガワリハビリテーションビョウイン", "病院", 1, "リハビリテーション科", 2, "steady"),
    ("東浜療養病院", "ヒガシハマリョウヨウビョウイン", "病院", 4, "内科・療養", 2, "steady"),
    ("県立総合医療センター（架空）", "ケンリツソウゴウイリョウセンター", "病院", 0, "高度急性期", 1, "steady"),
    ("介護老人保健施設 しのおか苑", "シノオカエン", "介護老人保健施設", 0, "", 2, "steady"),
    ("特別養護老人ホーム きたがわの里", "キタガワノサト", "特別養護老人ホーム", 1, "", 1, "steady"),
    ("サービス付き高齢者向け住宅 なごみ", "ナゴミ", "有料老人ホーム・サ高住", 2, "", 1, "steady"),
    ("訪問看護ステーション あおぞら", "アオゾラ", "訪問看護ステーション", 0, "", 1, "steady"),
    ("訪問看護ステーション みなみ", "ミナミ", "訪問看護ステーション", 2, "", 1, "steady"),
    ("居宅介護支援事業所 ささえ", "ササエ", "居宅介護支援事業所", 0, "", 0, "steady"),
    ("居宅介護支援事業所 ひだまり", "ヒダマリ", "居宅介護支援事業所", 1, "", 0, "steady"),
    ("南原地域包括支援センター", "ミナミハラチイキホウカツ", "地域包括支援センター", 2, "", 0, "steady"),
    ("しのおか薬局 本店", "シノオカヤッキョク", "薬局", 0, "", 0, "steady"),
    ("ひがしはま調剤薬局", "ヒガシハマチョウザイヤッキョク", "薬局", 4, "", 0, "steady"),
]

INTERNAL_DOCTORS = [("内科", "青木 誠", "アオキ マコト"), ("内科", "石井 由美", "イシイ ユミ"), ("循環器内科", "上田 大輔", "ウエダ ダイスケ"),
                    ("消化器内科", "大野 健太", "オオノ ケンタ"), ("消化器内科", "片山 美咲", "カタヤマ ミサキ"), ("呼吸器内科", "北村 修", "キタムラ オサム"),
                    ("外科", "工藤 隆", "クドウ タカシ"), ("整形外科", "小松 翔", "コマツ ショウ"), ("整形外科", "斎藤 博", "サイトウ ヒロシ"),
                    ("脳神経外科", "島田 勇", "シマダ イサム"), ("小児科", "杉山 陽子", "スギヤマ ヨウコ"), ("産婦人科", "瀬戸 恵子", "セト ケイコ"),
                    ("眼科", "竹内 和夫", "タケウチ カズオ"), ("泌尿器科", "辻 正雄", "ツジ マサオ")]

DEPT_BY_KEYWORD = {"整形": "整形外科", "小児": "小児科", "こども": "小児科", "眼科": "眼科", "耳鼻": "耳鼻咽喉科", "循環器": "循環器内科",
                   "ハート": "循環器内科", "胃腸": "消化器内科", "消化器": "消化器内科", "泌尿器": "泌尿器科", "皮膚": "皮膚科",
                   "レディース": "産婦人科", "呼吸器": "呼吸器内科"}


def reset_database():
    db.drop_tables(ALL_MODELS, safe=True)
    db.create_tables(ALL_MODELS, safe=True)
    seed_defaults()


def _name(rng):
    sn = rng.choice(SURNAMES)
    female = rng.random() < 0.52
    gn = rng.choice(GIVEN_F if female else GIVEN_M)
    return f"{sn[0]} {gn[0]}", f"{sn[1]} {gn[1]}", "女" if female else "男"


def _pick_dept(fac, rng, depts):
    for kw, d in DEPT_BY_KEYWORD.items():
        if kw in fac.name or kw in fac.departments:
            if rng.random() < 0.75:
                return depts[d]
    return depts[rng.choice(["内科", "内科", "消化器内科", "循環器内科", "外科", "整形外科", "呼吸器内科", "脳神経外科", "泌尿器科"])]


def load_demo(seed=20261020, today=None):
    rng = random.Random(seed)
    today = today or dt.date.today()
    from .core import get_setting
    if User.select().exists() and get_setting("demo_database") != "1":
        raise ValueError("既存の通常DBをデモ用に初期化できません。空のDBを指定してください")
    reset_database()
    with db.atomic():
        set_setting("demo_database", "1")
        set_setting("hospital_name", "篠丘さくら総合病院（デモ）")
        set_setting("unit_name", "地域医療連携室")
        set_setting("hospital_postal", "669-2300")
        set_setting("hospital_address", "架空県篠丘市中央1-1-1")
        set_setting("hospital_phone", "0795-00-0000")
        set_setting("hospital_fax", "0795-00-0001")
        set_setting("unit_phone", "内線 2101 ／ 直通 0795-00-0010")
        set_setting("unit_fax", "0795-00-0011")
        set_setting("setup_done", "1")
        pw = hash_password(DEMO_PASSWORD)
        users = {}
        for un, dn, role in [("admin", "管理 太郎", "admin"), ("renkei", "連携 さくら", "staff"), ("msw", "相談 みのり", "staff"),
                             ("doctor", "大野 健太", "doctor"), ("doctor2", "小松 翔", "doctor"), ("iji", "医事 一郎", "iji"),
                             ("kanri", "事務長 次郎", "manager"), ("etsuran", "閲覧 花子", "viewer")]:
            users[un] = User.create(username=un, display_name=dn, role=role, password_hash=pw)
        depts = {d.name: d for d in Department.select()}
        phys = []
        for dept, name, kana in INTERNAL_DOCTORS:
            p = Physician.create(name=name, kana=kana, department=depts[dept], code=f"D{len(phys) + 101}")
            phys.append(p)
        Physician.update(user=users["doctor"]).where(Physician.name == "大野 健太").execute()
        Physician.update(user=users["doctor2"]).where(Physician.name == "小松 翔").execute()
        phys_by_dept = {}
        for p in phys:
            phys_by_dept.setdefault(p.department_id, []).append(p)

        # ---------------- 連携先
        facs = []
        start = add_months(today.replace(day=1), -20)
        for i, (name, kana, kind, ai, deps, w, pattern) in enumerate(FACILITIES):
            area, zip3 = AREAS[ai]
            dr_name, dr_kana, _ = _name(rng)
            f = Facility.create(code=f"28{ai}{i:04d}", name=name, kana=kana, kind=kind, postal=f"{zip3}{rng.randint(10, 99)}",
                                address=f"架空県{area}{rng.choice(['本町', '新町', '栄町', '旭町', '緑町'])}{rng.randint(1, 9)}-{rng.randint(1, 30)}",
                                area=area, phone=f"0795-{rng.randint(10, 99)}-{rng.randint(1000, 9999)}",
                                fax=f"0795-{rng.randint(10, 99)}-{rng.randint(1000, 9999)}",
                                representative=(dr_name if kind in ("診療所", "病院", "歯科診療所") else f"施設長 {dr_name}"),
                                departments=deps, is_registered=(w >= 4 and rng.random() < 0.8),
                                registered_date=add_months(start, -rng.randint(1, 40)) if w >= 4 else None,
                                created_at=dt.datetime.combine(add_months(start, -24), dt.time(9)))
            f._w, f._pattern = w, pattern
            facs.append(f)
            if kind in ("診療所", "病院", "歯科診療所"):
                FacilityDoctor.create(facility=f, name=dr_name, kana=dr_kana, department=deps.split("・")[0], is_registered=f.is_registered)
                if kind == "病院" or rng.random() < 0.3:
                    n2, k2, _ = _name(rng)
                    FacilityDoctor.create(facility=f, name=n2, kana=k2, department=deps.split("・")[-1])
        by_name = {f.name: f for f in facs}
        # 閉院・承継の履歴
        closed, succ = by_name["すずき医院"], by_name["すずき内科ファミリークリニック"]
        close_date = add_months(today, -9)
        closed.status, closed.successor = "succeeded", succ
        closed.save()
        FacilityHistory.create(facility=closed, date=close_date, kind="承継", description=f"院長引退に伴い承継\n承継先：{succ.name}", created_by="連携 さくら")
        FacilityHistory.create(facility=succ, date=close_date, kind="承継", description=f"{closed.name} を承継（院長のご子息が開業）", created_by="連携 さくら")
        succ.created_at = dt.datetime.combine(close_date, dt.time(9))
        succ.save()
        f = by_name["きたがわ整形外科医院"]
        FacilityHistory.create(facility=f, date=add_months(today, -8), kind="院長交代", description="院長が交代（前院長は顧問として週1回診療）", created_by="連携 さくら")
        f = by_name["もり耳鼻咽喉科"]
        FacilityHistory.create(facility=f, date=add_months(today, -7), kind="移転", description="所在地：篠丘市本町 → 篠丘市栄町（駅前ビル2F）", created_by="相談 みのり")
        f = by_name["東浜療養病院"]
        FacilityHistory.create(facility=f, date=add_months(today, -3), kind="名称変更", description="名称：東浜病院 → 東浜療養病院", created_by="連携 さくら")
        for f in facs[:8]:
            FacilityHistory.create(facility=f, date=f.registered_date or add_months(start, -6), kind="連携登録", description="連携登録医療機関として登録", created_by="system")

        # ---------------- 紹介
        referrers = [f for f in facs if f._w > 0]
        weights = [f._w for f in referrers]
        stages = {s.name: s for s in ReplyStage.select()}
        routes = ["FAX予約"] * 7 + ["電話予約"] * 2 + ["紹介状持参（予約なし）"] * 2 + ["地域医療連携ネットワーク"]
        purposes = ["精査・診断", "精査・診断", "治療", "手術", "入院", "検査のみ（共同利用）"]
        patients = []
        day = start
        pid = 100000
        while day <= today + dt.timedelta(days=14):
            if day.weekday() < 5:
                for _ in range(rng.choice([1, 2, 3, 3, 4, 4, 5])):
                    fac = rng.choices(referrers, weights)[0]
                    months_ago = (today - day).days / 30
                    if fac._pattern == "dormant" and months_ago < 8:
                        continue
                    if fac._pattern == "new" and months_ago > 5:
                        continue
                    if fac._pattern == "closed" and day > close_date:
                        continue
                    if fac._pattern == "successor" and day < close_date:
                        continue
                    if day > today:
                        continue
                    if rng.random() < 0.15 and patients:
                        pat = rng.choice(patients)
                    else:
                        pid += rng.randint(1, 37)
                        n, k, sx = _name(rng)
                        pat = Patient.create(patient_no=str(pid), name=n, kana=k, sex=sx,
                                             birthdate=dt.date(rng.randint(1932, 2022), rng.randint(1, 12), rng.randint(1, 28)))
                        patients.append(pat)
                    dept = _pick_dept(fac, rng, depts)
                    ph = rng.choice(phys_by_dept.get(dept.id) or phys)
                    route = rng.choice(routes)
                    appt = day if route == "紹介状持参（予約なし）" else day + dt.timedelta(days=rng.randint(1, 14))
                    while appt.weekday() >= 5:
                        appt += dt.timedelta(days=1)
                    r = Referral(received_date=day, route=route, facility=fac, facility_doctor=(fac.doctors.first().name + " 先生") if fac.doctors.count() else "",
                                 patient=pat, department=dept, physician=ph, purpose=rng.choice(purposes), appointment_date=appt,
                                 appointment_time=rng.choice(["9:00", "9:30", "10:00", "10:30", "11:00", "14:00", "14:30"]),
                                 is_first_visit=rng.random() < 0.88, is_emergency=rng.random() < 0.04, created_by="連携 さくら",
                                 fax_confirm_sent=day if route == "FAX予約" else None)
                    if appt < today - dt.timedelta(days=2) or (appt < today and rng.random() < 0.7):
                        x = rng.random()
                        if x < 0.92:
                            r.status, r.visit_date = "visited", appt
                            r.admitted = rng.random() < 0.18
                            if r.admitted:
                                dd = appt + dt.timedelta(days=rng.randint(4, 25))
                                r.discharge_date = dd if dd < today else None
                        elif x < 0.97:
                            r.status = "no_show"
                            r.no_show_reason = rng.choice(["患者都合キャンセル", "連絡なし", "症状改善", "他院を受診"])
                            r.no_show_followup = f"{appt + dt.timedelta(days=1):%m/%d} 紹介元へFAXで未受診を報告"
                        else:
                            r.status = "cancelled"
                            r.no_show_reason = "患者都合キャンセル"
                    else:
                        r.status = "booked"
                    r.save()
                    for rl in ensure_auto_replies(r):
                        _settle_reply(rl, r, rng, today)
                    if r.admitted and r.status == "visited":
                        st = stages["退院報告"] if r.discharge_date else stages["経過報告"]
                        base = r.discharge_date or r.visit_date
                        rl = ReplyLetter.create(referral=r, stage=st, physician=ph, due_date=base + dt.timedelta(days=st.due_days))
                        _settle_reply(rl, r, rng, today)
            day += dt.timedelta(days=1)

        # ---------------- 逆紹介
        rev_targets = [f for f in facs if f.kind in ("診療所", "病院", "介護老人保健施設", "特別養護老人ホーム", "有料老人ホーム・サ高住") and f.status == "active"]
        rev_w = [max(f._w, 1) for f in rev_targets]
        visited = list(Referral.select().where(Referral.status == "visited"))
        day = start
        while day <= today:
            if day.weekday() < 5:
                for _ in range(rng.choice([1, 2, 2, 3, 3, 4])):
                    if rng.random() < 0.55 and visited:
                        ref = rng.choice(visited)
                        if ref.visit_date and ref.visit_date < day and ref.facility and ref.facility.status == "active":
                            fac, pat, dept, ph, orig = ref.facility, ref.patient, ref.department, ref.physician, ref
                        else:
                            continue
                    else:
                        fac = rng.choices(rev_targets, rev_w)[0]
                        n, k, sx = _name(rng)
                        pid += rng.randint(1, 37)
                        pat = Patient.create(patient_no=str(pid), name=n, kana=k, sex=sx, birthdate=dt.date(rng.randint(1932, 2015), rng.randint(1, 12), rng.randint(1, 28)))
                        dept = _pick_dept(fac, rng, depts)
                        ph = rng.choice(phys_by_dept.get(dept.id) or phys)
                        orig = None
                    age = (today - day).days
                    rep = "waiting"
                    rep_date = None
                    if age > 10 and rng.random() < (0.95 if age > 60 else 0.6):
                        rep, rep_date = "received", day + dt.timedelta(days=rng.randint(7, min(age, 60)))
                    elif rng.random() < 0.1:
                        rep = "not_needed"
                    ReverseReferral.create(date=day, patient=pat, department=dept, physician=ph, facility=fac,
                                           facility_doctor=fac.representative, origin_referral=orig,
                                           reason=rng.choice(["症状安定", "症状安定", "かかりつけ医へ戻す", "在宅療養へ移行", "専門治療終了", "施設入所"]),
                                           letter_sent_date=day if rng.random() < 0.93 or age > 7 else None,
                                           letter_method=rng.choice(["患者持参", "患者持参", "FAX", "郵送"]),
                                           report_status=rep, report_received_date=rep_date, created_by="相談 みのり")
            day += dt.timedelta(days=1)

        # ---------------- 訪問・面談
        staff = ["連携 さくら", "相談 みのり"]
        for f in facs:
            if f.kind in ("薬局",):
                continue
            for _ in range(rng.randint(0, 4)):
                d = today - dt.timedelta(days=rng.randint(5, 600))
                ContactLog.create(facility=f, date=d, kind=rng.choice(["訪問", "挨拶回り", "面談", "電話", "オンライン面談"]),
                                  staff=rng.choice(staff), attendees=f.representative,
                                  summary=rng.choice(["新任医師の紹介と外来担当表をお届け。", "予約枠の取り方について要望あり（午後枠を増やしてほしい）。",
                                                      "返書が遅いとのご指摘。担当科へ共有済み。", "連携会のご案内。参加予定とのこと。",
                                                      "逆紹介患者の受け入れについて相談。在宅医療も対応可能。", "整形外科の手術待ち期間についてご質問。"]),
                                  next_action=rng.choice(["", "", "外来担当表を郵送", "3か月後に再訪問"]),
                                  next_date=today + dt.timedelta(days=rng.randint(1, 30)) if rng.random() < 0.15 else None)
        ContactLog.create(facility=by_name["はまかぜ在宅クリニック"], date=add_months(today, -5), kind="面談", staff="連携 さくら",
                          attendees="院長", summary="新規開業のご挨拶に来院。在宅看取りまで対応可。逆紹介先として院内に周知する。",
                          next_action="医局会で紹介", next_date=today + dt.timedelta(days=7))

        # ---------------- 退院前連絡
        cm_facs = [f for f in facs if f.kind in ("居宅介護支援事業所", "訪問看護ステーション", "介護老人保健施設", "特別養護老人ホーム", "地域包括支援センター")]
        for _ in range(45):
            d = today - dt.timedelta(days=rng.randint(0, 240))
            n, k, sx = _name(rng)
            pid += rng.randint(1, 37)
            pat = Patient.create(patient_no=str(pid), name=n, kana=k, sex=sx, birthdate=dt.date(rng.randint(1928, 1960), rng.randint(1, 12), rng.randint(1, 28)))
            f = rng.choice(cm_facs)
            cn, _, _ = _name(rng)
            DischargeContact.create(date=d, patient=pat, facility=f, contact_person=f"{cn}（ケアマネジャー）" if "居宅" in f.kind else cn,
                                    kind=rng.choice(["退院前カンファレンス", "電話", "電話", "FAX", "来院面談"]), ward=rng.choice(["3階東病棟", "4階西病棟", "5階病棟", "地域包括ケア病棟"]),
                                    planned_discharge=d + dt.timedelta(days=rng.randint(2, 14)),
                                    summary=rng.choice(["ADL：歩行器で自立。退院後は訪問看護週1回、通所リハ週2回で調整。", "独居。配食サービスの導入を依頼。",
                                                        "嚥下機能低下あり。とろみ食。ショートステイ利用を検討。", "退院前カンファレンス実施。主治医・病棟看護師・リハ・ケアマネ出席。"]),
                                    next_action=rng.choice(["", "退院日をケアマネへ連絡", "サマリー送付"]), staff=rng.choice(staff))

        # ---------------- 連携会
        ev = LiaisonEvent.create(name="第14回 篠丘地域医療連携の会", date=today + dt.timedelta(days=24), venue="当院 3階 講堂",
                                 description="講演：心不全の地域連携パス／意見交換会")
        for f in facs:
            if f.kind in ("診療所", "病院") and f.status == "active" and f.send_dm:
                EventInvite.create(event=ev, facility=f, addressee=f.representative, sent=True,
                                   attendance=rng.choice(["未回答", "未回答", "出席", "欠席"]), attendees=rng.choice([0, 1, 1, 2]))
        LiaisonEvent.create(name="第13回 篠丘地域医療連携の会", date=add_months(today, -6), venue="当院 3階 講堂", description="講演：骨粗鬆症の連携")

        # ---------------- 月次手入力値（医事課の初診患者数など）
        m = start
        while m < today.replace(day=1):
            ym = f"{m.year:04d}-{m.month:02d}"
            fv = rng.randint(250, 320)
            MonthlyFigure.create(ym=ym, variable="first_visit", value=fv)
            MonthlyFigure.create(ym=ym, variable="emergency_first", value=rng.randint(30, 55))
            MonthlyFigure.create(ym=ym, variable="night_holiday_first", value=rng.randint(20, 40))
            m = add_months(m, 1)

        # デモでログインする医師には、必ず未作成の返書がいくつかある状態にする
        for uname in ("doctor", "doctor2"):
            ph = Physician.get(Physician.user == users[uname])
            recent = (ReplyLetter.select().join(Referral).where((ReplyLetter.physician == ph) & (ReplyLetter.status == "sent"))
                      .order_by(Referral.visit_date.desc()).limit(3))
            for i, rl in enumerate(list(recent)):
                rl.status, rl.sent_date, rl.written_date, rl.sent_method, rl.sent_by = "pending", None, None, "", ""
                rl.due_date = today + dt.timedelta(days=[-3, 2, 6][i])
                rl.save()
        Notification.create(user=users["doctor"], message="返書の督促：未作成の返書があります。ご確認をお願いします。", link="/my/replies")
    return True


def _settle_reply(rl, r, rng, today):
    """古い返書は送付済に、最近のものは未作成・作成済・一部期限超過にする"""
    if not rl.due_date:
        return
    age = (today - (r.visit_date or r.received_date)).days
    x = rng.random()
    if age > 45 or (age > 20 and x < 0.85) or (age > 8 and x < 0.45):
        lag = rng.choice([2, 3, 5, 7, 9, 12, 13, 16, 20]) if rl.stage.name == "来院報告" else rng.randint(5, 30)
        sent = (r.visit_date or r.received_date) + dt.timedelta(days=lag)
        if sent >= today:
            sent = today - dt.timedelta(days=1)
        rl.status, rl.written_date, rl.sent_date = "sent", sent - dt.timedelta(days=1), sent
        rl.sent_method = rng.choice(["FAX", "FAX", "郵送", "患者持参"])
        rl.sent_by = rng.choice(["連携 さくら", "相談 みのり"])
    elif x < 0.95:
        rl.status = "written" if rng.random() < 0.3 else "pending"
        if rl.due_date < today and rng.random() < 0.6:
            rl.remind_count, rl.last_reminded = 1, rl.due_date + dt.timedelta(days=2)
    else:
        rl.status = "not_needed"
        rl.note = "不要理由：紹介元より返書不要の連絡あり"
    rl.save()
