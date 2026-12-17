"""バックアップと復元（SQLite のオンラインバックアップAPIを使うので、稼働中でも安全に取れる）"""
import datetime as dt
import glob
import re
import os
import sqlite3
from contextlib import closing
from pathlib import Path

from .config import BACKUP_DIR
from .models import ALL_MODELS, db


def make_backup(label="manual"):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    name = f"renkei_{dt.datetime.now():%Y%m%d_%H%M%S_%f}_{label}.db"
    path = os.path.join(BACKUP_DIR, name)
    with closing(sqlite3.connect(path)) as dst:
        db.connection().backup(dst)
    return path


def backup_path(name):
    if not re.fullmatch(r"renkei_[0-9]{8}_[0-9]{6}(?:_[0-9]{6})?_(?:manual|auto|before_restore)\.db", name):
        return None
    path = os.path.join(BACKUP_DIR, name)
    if os.path.islink(path) or not os.path.isfile(path) or os.path.samefile(path, db.database):
        return None
    return path


def list_backups():
    out = []
    for p in sorted(glob.glob(os.path.join(BACKUP_DIR, "renkei_*.db")), reverse=True):
        if not backup_path(os.path.basename(p)):
            continue
        out.append({"name": os.path.basename(p), "size": os.path.getsize(p),
                    "mtime": dt.datetime.fromtimestamp(os.path.getmtime(p))})
    return out


def prune_backups(keep=30):
    if keep < 1:
        raise ValueError("keep must be positive")
    files = [os.path.join(BACKUP_DIR, b["name"]) for b in list_backups() if b["name"].endswith("_auto.db")]
    removed = 0
    for p in files[keep:]:
        os.remove(p)
        removed += 1
    return removed


def validate_backup(path):
    try:
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as con:
            con.execute("PRAGMA trusted_schema=OFF")
            if con.execute("SELECT 1 FROM sqlite_master WHERE type IN ('trigger','view')").fetchone():
                return "未対応のトリガーまたはビューがあります"
            for model in ALL_MODELS:
                table = model._meta.table_name
                columns = {row[1] for row in con.execute(f'PRAGMA table_info("{table}")')}
                if not set(model._meta.columns).issubset(columns):
                    return f"必要なテーブルまたは列が不足しています（{table}）"
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                return "整合性チェックに失敗しました"
            if con.execute("PRAGMA foreign_key_check").fetchone():
                return "参照先のないデータがあります"
    except sqlite3.DatabaseError as e:
        return f"SQLiteのデータベースとして読めません（{e}）"
    return None


def restore_from(path):
    """稼働中のDBへバックアップの内容を書き戻す（復元前に自動で退避バックアップを作る）"""
    if Path(path).resolve() == Path(db.database).resolve():
        raise ValueError("使用中のDBは復元元に指定できません")
    err = validate_backup(path)
    if err:
        raise ValueError(err)
    before = make_backup("before_restore")
    with closing(sqlite3.connect(path)) as src:
        src.backup(db.connection())
    from .models import Session, Setting
    with db.atomic():
        Session.delete().execute()
        Setting.update(value="").where(Setting.key == "api_token").execute()
    return before
