"""初期マスタ・初期設定

ここに入る数値（返書の標準期限日数、紹介率の算出式など）はすべて「サンプル」です。
病院ごとの運用・最新の通知に合わせて、画面の「マスタ」「集計定義」から変更してください。
"""
import datetime as dt

from .models import (Setting, Department, ReplyStage, ChoiceItem, StatVariable, RateDefinition,
                     RateVersion, CsvMapping, db)

DEFAULT_SETTINGS = {
    "hospital_name": "（病院名未設定）",
    "unit_name": "地域医療連携室",
    "hospital_postal": "",
    "hospital_address": "",
    "hospital_phone": "",
    "hospital_fax": "",
    "unit_phone": "",
    "unit_fax": "",
    "fiscal_start_month": "4",
    "due_soon_days": "3",
    "dormant_months": "6",
    "dormant_min_count": "2",
    "new_source_months": "12",
    "mask_patient_in_lists": "0",
    "session_timeout_min": "60",
    "password_min_length": "8",
    "lockout_threshold": "5",
    "lockout_minutes": "15",
    "api_token": "",
    "fax_cover_note": "いつも大変お世話になっております。下記の書類を送付いたします。ご査収のほどよろしくお願い申し上げます。",
    "remind_message": "返書の期限が近づいている／超過している紹介があります。ご確認をお願いします。",
    "label_layout": "a4_12",
    "setup_done": "0",
}

CHOICES = {
    "facility_kind": ["病院", "診療所", "歯科診療所", "介護老人保健施設", "特別養護老人ホーム", "有料老人ホーム・サ高住",
                      "居宅介護支援事業所", "訪問看護ステーション", "薬局", "地域包括支援センター", "行政", "その他"],
    "referral_route": ["FAX予約", "電話予約", "紹介状持参（予約なし）", "地域医療連携ネットワーク", "救急搬送", "その他"],
    "referral_purpose": ["精査・診断", "治療", "手術", "入院", "セカンドオピニオン", "検査のみ（共同利用）", "その他"],
    "no_show_reason": ["患者都合キャンセル", "連絡なし", "他院を受診", "症状改善", "入院中・施設入所", "死亡", "その他"],
    "reverse_reason": ["症状安定", "在宅療養へ移行", "患者希望", "専門治療終了", "施設入所", "かかりつけ医へ戻す", "その他"],
    "send_method": ["FAX", "郵送", "患者持参", "地域医療連携ネットワーク", "電子紹介状", "その他"],
    "contact_kind": ["訪問", "挨拶回り", "面談", "電話", "連携会", "オンライン面談", "その他"],
    "history_kind": ["開院", "閉院", "承継", "医師交代", "院長交代", "移転", "名称変更", "連携登録", "連携登録解除", "その他"],
    "discharge_kind": ["退院前カンファレンス", "電話", "FAX", "来院面談", "訪問", "オンライン", "その他"],
}

DEPARTMENTS = ["内科", "循環器内科", "消化器内科", "呼吸器内科", "外科", "整形外科", "脳神経外科", "小児科",
               "産婦人科", "眼科", "耳鼻咽喉科", "皮膚科", "泌尿器科", "放射線科", "リハビリテーション科"]

REPLY_STAGES = [
    # (名称, 期限日数, 起算, 自動作成, 並び)
    ("来院報告", 14, "visit", True, 1),
    ("経過報告", 30, "manual", False, 2),
    ("退院報告", 14, "manual", False, 3),
    ("最終報告", 30, "manual", False, 4),
]

STAT_VARIABLES = [
    ("ref_received", "紹介受付件数", "auto", "受付日が当月の紹介件数（取消を除く）"),
    ("ref_visited", "紹介受診件数", "auto", "受診日が当月で、状態が受診済の紹介件数"),
    ("ref_first", "紹介初診患者数", "auto", "受診済かつ「初診」の紹介件数（受診日基準）"),
    ("ref_emergency", "紹介のうち救急搬送", "auto", "受診済かつ「救急搬送」フラグの紹介件数（受診日基準）"),
    ("ref_noshow", "未受診件数", "auto", "予約日が当月で、状態が未受診の件数"),
    ("rev_count", "逆紹介件数", "auto", "逆紹介日が当月の件数"),
    ("rev_letter", "逆紹介 紹介状送付件数", "auto", "逆紹介日が当月で紹介状送付日が入っている件数"),
    ("first_visit", "初診患者数", "manual", "医事課から毎月入力（定義は病院の算定ルールに従う）"),
    ("emergency_first", "救急搬送初診患者数", "manual", "医事課から毎月入力"),
    ("night_holiday_first", "休日・夜間初診患者数", "manual", "医事課から毎月入力（算出式で使う場合のみ）"),
]

SAMPLE_NOTE = ("【サンプル】初期値は動作確認用の例です。紹介率・逆紹介率の定義は病院の区分や"
               "診療報酬・施設基準の通知の版によって異なります。必ず最新の通知と自院の区分を確認して編集してください。")

RATE_DEFS = [
    # code, name, sort, active, numerator, denominator
    ("referral_rate", "紹介率", 1, True, "ref_first + emergency_first", "first_visit"),
    ("reverse_rate", "逆紹介率", 2, True, "rev_count", "first_visit"),
    ("referral_rate_alt", "紹介率（分母から救急・休日夜間を除く例）", 3, False,
     "ref_first", "first_visit - emergency_first - night_holiday_first"),
]


def seed_defaults():
    with db.atomic():
        for k, v in DEFAULT_SETTINGS.items():
            Setting.get_or_create(key=k, defaults={"value": v})
        if not ChoiceItem.select().exists():
            for cat, labels in CHOICES.items():
                for i, label in enumerate(labels):
                    ChoiceItem.create(category=cat, label=label, sort=i)
        if not Department.select().exists():
            for i, name in enumerate(DEPARTMENTS):
                Department.create(name=name, sort=i)
        if not ReplyStage.select().exists():
            for name, days, base, auto, sort in REPLY_STAGES:
                ReplyStage.create(name=name, due_days=days, base=base, auto_create=auto, sort=sort)
        for i, (key, label, kind, desc) in enumerate(STAT_VARIABLES):
            StatVariable.get_or_create(key=key, defaults={"label": label, "kind": kind, "description": desc, "sort": i})
        if not RateDefinition.select().exists():
            for code, name, sort, active, num, den in RATE_DEFS:
                d = RateDefinition.create(code=code, name=name, sort=sort, active=active)
                RateVersion.create(definition=d, valid_from=dt.date(2000, 4, 1), numerator=num, denominator=den,
                                   multiplier=100, source_note=SAMPLE_NOTE, is_sample=True, created_by="system")
        if not CsvMapping.select().exists():
            import json
            CsvMapping.create(
                name="サンプル：電子カルテ 紹介患者一覧", target="referral", encoding="cp932", date_format="%Y/%m/%d",
                mapping=json.dumps({
                    "received_date": "受付日", "patient_no": "患者ID", "patient_name": "患者氏名",
                    "patient_kana": "カナ氏名", "sex": "性別", "birthdate": "生年月日",
                    "facility_name": "紹介元医療機関", "facility_doctor": "紹介元医師", "department": "診療科",
                    "physician": "担当医", "appointment_date": "予約日", "visit_date": "受診日",
                    "is_first_visit": "初再診",
                }, ensure_ascii=False),
                value_map=json.dumps({"is_first_visit": {"初診": "1", "再診": "0"}}, ensure_ascii=False),
                key_columns="patient_no,received_date",
                note="列名は病院ごとに異なります。実際のCSVの見出しに合わせて編集してください。")
            CsvMapping.create(
                name="サンプル：医事会計 逆紹介（診療情報提供料算定）一覧", target="reverse", encoding="cp932",
                date_format="%Y%m%d",
                mapping=json.dumps({
                    "date": "算定日", "patient_no": "患者番号", "patient_name": "氏名", "department": "診療科",
                    "physician": "医師", "facility_name": "提供先医療機関",
                }, ensure_ascii=False),
                key_columns="patient_no,date",
                note="診療情報提供料の算定データから逆紹介を作る例。算定項目の扱いは自院の運用に合わせてください。")
