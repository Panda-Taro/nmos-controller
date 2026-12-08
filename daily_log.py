# daily_log.py - 日付ごとのログファイル切り替えと古いログの削除
#
# 従来はサービスを起動した日の YYYY-MM-DD.log に書き続けていたため、
# 長期間連続で動かすと1つのファイルが大きくなり続けていた。
# ここでは日付が変わったら新しい YYYY-MM-DD.log へ切り替える
# （ファイル名の形式は従来と同じなので、System画面のログ表示・
#   エクスポートはそのまま使える）。
#
# 古いログの削除は「最後に書き込まれた日時」で判断する。
# （従来のログはファイル名＝起動した日のため、名前が古くても
#   最近まで書き込まれていることがある。名前の日付で判断すると
#   最近の記録まで消してしまう）
# 削除対象は YYYY-MM-DD.log という名前のファイルのみ。

import logging
import os
import re
import time
from datetime import date, datetime
from pathlib import Path

DEFAULT_RETENTION_DAYS = 90

_LOG_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}\.log$")


def log_path_for(log_dir: Path, d: date) -> Path:
    return Path(log_dir) / f"{d.strftime('%Y-%m-%d')}.log"


def cleanup_old_logs(log_dir, retention_days: int,
                     keep: Path | None = None) -> list[str]:
    """
    最終書き込みが retention_days 日より前の YYYY-MM-DD.log を削除する。
    削除したファイル名の一覧を返す。
    """
    log_dir = Path(log_dir)
    cutoff  = time.time() - retention_days * 86400
    keep_name = keep.name if keep else None
    deleted = []
    try:
        entries = list(log_dir.iterdir())
    except OSError:
        return deleted
    for p in entries:
        if not _LOG_NAME_RE.match(p.name) or p.name == keep_name:
            continue
        try:
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink()
                deleted.append(p.name)
        except OSError:
            pass
    return deleted


class DailyFileHandler(logging.FileHandler):
    """日付が変わったら YYYY-MM-DD.log へ切り替えるログハンドラ"""

    def __init__(self, log_dir, retention_days: int = DEFAULT_RETENTION_DAYS):
        self.log_dir        = Path(log_dir)
        self.retention_days = retention_days
        self._current_date  = date.today()
        super().__init__(
            log_path_for(self.log_dir, self._current_date),
            encoding="utf-8"
        )

    def emit(self, record):
        # ※ ここはハンドラのロック内で呼ばれる。ここからログを出すと
        #   自分自身を呼び直すことになるため、ログは出さない。
        try:
            record_date = datetime.fromtimestamp(record.created).date()
            if record_date != self._current_date:
                self._switch_to(record_date)
        except Exception:
            self.handleError(record)
        super().emit(record)

    def _switch_to(self, new_date: date):
        self._current_date = new_date
        if self.stream:
            try:
                self.stream.flush()
                self.stream.close()
            finally:
                self.stream = None
        self.baseFilename = os.path.abspath(
            log_path_for(self.log_dir, new_date)
        )
        # 次の emit() で新しいファイルが開かれる（FileHandlerの標準動作）
        cleanup_old_logs(
            self.log_dir, self.retention_days,
            keep=Path(self.baseFilename)
        )


def get_retention_days(config: dict) -> int:
    """
    config.json の log.retention_days（無ければ90日）。
    ※ config.json には書き込まない（キーが無ければ既定値として扱うだけ）
    """
    value = config.get("log", {}).get("retention_days", DEFAULT_RETENTION_DAYS)
    try:
        value = int(value)
    except (TypeError, ValueError):
        return DEFAULT_RETENTION_DAYS
    return value if value >= 1 else DEFAULT_RETENTION_DAYS
