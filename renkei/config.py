# -*- coding: utf-8 -*-
"""RenkeiNavi 設定ローダー

`config.py` が存在すれば読み込み、設定値を環境変数で上書き可能な形で提供します。
優先順位: 環境変数 (RENKEI_*) > config.py > デフォルト値
"""
import os
import runpy

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# config.py の読み込みを試みる
_config = {}
_path = os.path.join(PROJECT_DIR, "config.py")
if os.path.isfile(_path):
    _config = runpy.run_path(_path)


def get(key, default=None):
    """config.py から設定値を取得（存在しない場合は default）"""
    return _config.get(key, default)


def get_bool(key, env_var=None, default=False):
    """Boolean 設定値を取得（環境変数を優先）"""
    if env_var and env_var in os.environ:
        return os.environ[env_var].strip().lower() in ("1", "true", "yes", "on")
    cfg_val = _config.get(key)
    if cfg_val is not None:
        if isinstance(cfg_val, bool):
            return cfg_val
        return str(cfg_val).strip().lower() in ("1", "true", "yes", "on")
    return default


def get_float(key, env_var=None, default=0.0):
    """Float 設定値を取得（環境変数を優先）"""
    if env_var and env_var in os.environ:
        try:
            return float(os.environ[env_var] or 0)
        except (ValueError, TypeError):
            return default
    cfg_val = _config.get(key)
    if cfg_val is not None:
        try:
            return float(cfg_val or 0)
        except (ValueError, TypeError):
            return default
    return default


def get_int(key, env_var=None, default=0):
    """Int 設定値を取得（環境変数を優先）"""
    if env_var and env_var in os.environ:
        try:
            return int(os.environ[env_var])
        except (ValueError, TypeError):
            return default
    cfg_val = _config.get(key)
    if cfg_val is not None:
        try:
            return int(cfg_val)
        except (ValueError, TypeError):
            return default
    return default


def get_str(key, env_var=None, default=""):
    """String 設定値を取得（環境変数を優先）"""
    if env_var and env_var in os.environ:
        return os.environ[env_var]
    cfg_val = _config.get(key)
    if cfg_val is not None:
        return str(cfg_val)
    return default


# 主要な設定定数
DATA_DIR = get_str("DATA_DIR", "RENKEI_DATA", os.path.join(PROJECT_DIR, "data"))
DB_PATH = get_str("DB_PATH", "RENKEI_DB", os.path.join(DATA_DIR, "renkei.db"))
BACKUP_DIR = get_str("BACKUP_DIR", "RENKEI_BACKUP_DIR", os.path.join(DATA_DIR, "backups"))
DEMO = get_bool("DEMO", "RENKEI_DEMO", False)
DEMO_RESET_HOURS = get_float("DEMO_RESET_HOURS", "RENKEI_DEMO_RESET_HOURS", 0.0)
HOST = get_str("HOST", "RENKEI_HOST", "127.0.0.1")
PORT = get_int("PORT", "RENKEI_PORT", 8080)
SECURE_COOKIE = get_bool("SECURE_COOKIE", "RENKEI_SECURE_COOKIE", False)
ACCESS_LOG = get_bool("ACCESS_LOG", "RENKEI_ACCESS_LOG", False)
