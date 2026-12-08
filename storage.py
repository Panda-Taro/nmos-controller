# storage.py - JSONファイルの安全な保存・読み込み
#
# 【保存】write_json_atomic()
#   従来の open(path, "w") は「ファイルを空にしてから書き込む」ため、
#   書き込み中の電源断・強制終了・ディスク満杯でファイルが空や途中までの
#   状態になり、全データが読めなくなるおそれがあった。
#   ここでは次の手順で保存し、途中で止まっても元のファイルが残るようにする。
#     ① 同じフォルダの一時ファイル(*.tmp)に書き込み、ディスクへ確実に書き出す
#     ② （backup=True の場合）今のファイルを *.bak として1世代残す
#     ③ 一時ファイルを本来の名前へ一瞬で差し替える（OSのrename）
#   書式（字下げ・日本語の書き方）とファイルの権限は従来と同じにする。
#
#   ※ RDS の registry.json は、Dockerコンテナへファイル単体で
#     マウントされているため、差し替え方式を使ってはいけない
#     （コンテナが差し替え前の古いファイルを見続ける）。
#     registry.json は control.sync_registry() で従来どおり上書きする。
#
# 【読み込み】load_json_with_recovery()
#   ファイルが壊れていて読めない場合、*.bak から自動で元に戻す。
#   壊れたファイルは *.broken-日時 として残し、ERRORログに記録する。

import json
import logging
import os
import shutil
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


def _tmp_path(path: Path, suffix: str) -> Path:
    return path.with_name(f"{path.name}{suffix}")


def backup_path(path) -> Path:
    path = Path(path)
    return _tmp_path(path, ".bak")


def _copy_durably(src: Path, dst: Path):
    """src の内容を dst に書き込み、ディスクへ確実に書き出す（権限もコピー）"""
    data = src.read_bytes()
    with open(dst, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    try:
        shutil.copymode(src, dst)
    except OSError:
        pass


def _fsync_dir(directory: Path):
    """差し替え（rename）自体をディスクへ確実に書き出す（Linuxのみ）"""
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return  # Windows等ではフォルダを開けないため省略
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _is_valid_json_file(path: Path) -> bool:
    try:
        with open(path, "r", encoding="utf-8") as f:
            json.load(f)
        return True
    except Exception:
        return False


def _make_backup(path: Path):
    """
    今のファイルを *.bak として残す。
    今のファイルが壊れている場合は、正常な *.bak を壊れた内容で
    上書きしないよう、バックアップを作らない。
    """
    if not _is_valid_json_file(path):
        logger.warning(
            f"{path.name} が読めない状態のため、"
            f"バックアップ(.bak)は更新しません"
        )
        return
    bak     = backup_path(path)
    bak_tmp = _tmp_path(path, ".bak.tmp")
    try:
        _copy_durably(path, bak_tmp)
        os.replace(bak_tmp, bak)
    except BaseException:
        _remove_quietly(bak_tmp)
        raise


def _remove_quietly(path: Path):
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass


def write_json_atomic(path, data, indent: int = 2, backup: bool = False):
    """
    JSONを安全に保存する（途中で止まっても元のファイルが残る）。
    保存に失敗した場合は例外を送出し、元のファイルは変更しない。
    """
    path = Path(path)

    # 先に文字列化しておく（変換エラーでファイルを触らないため）
    # json.dump(data, f, indent=..., ensure_ascii=False) と同じ内容になる
    text = json.dumps(data, indent=indent, ensure_ascii=False)

    tmp = _tmp_path(path, ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())

        if path.exists():
            # 権限（パーミッション）を元のファイルと同じにする
            try:
                shutil.copymode(path, tmp)
            except OSError:
                pass
            if backup:
                _make_backup(path)

        os.replace(tmp, path)
    except BaseException:
        _remove_quietly(tmp)
        raise

    _fsync_dir(path.parent)


def load_json_with_recovery(path):
    """
    JSONを読み込む。壊れていて読めない場合は *.bak から復旧する。
    ・ファイルが存在しない場合は FileNotFoundError（従来どおり）
    ・*.bak も無い／読めない場合は、元の読み込みエラーを送出（従来どおり）
    """
    path = Path(path)
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise
    except (ValueError, UnicodeDecodeError) as e:
        # json.JSONDecodeError は ValueError の一種
        original_error = e

    bak = backup_path(path)
    logger.error(
        f"{path.name} が壊れていて読み込めません: "
        f"{original_error}"
    )
    if not bak.exists():
        logger.error(
            f"{bak.name} が無いため復旧できません"
        )
        raise original_error

    try:
        with open(bak, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        logger.error(
            f"{bak.name} も読み込めないため復旧できません: {e}"
        )
        raise original_error

    # 壊れたファイルは調査用に別名でコピーを残し、.bak の内容で元に戻す
    # （本来のファイルは最後の差し替えまで消さない。途中で失敗しても
    #   ファイルが無くなる＝起動時に空のDBが作られる、ことを防ぐ）
    stamp  = datetime.now().strftime("%Y%m%d-%H%M%S")
    broken = _tmp_path(path, f".broken-{stamp}")
    restore_tmp = _tmp_path(path, ".restore.tmp")
    try:
        _copy_durably(bak, restore_tmp)
        shutil.copy2(path, broken)
        os.replace(restore_tmp, path)
        _fsync_dir(path.parent)
    except Exception as e:
        _remove_quietly(restore_tmp)
        logger.error(
            f"{path.name} の復旧ファイルの書き戻しに失敗しました"
            f"（読み込みは {bak.name} の内容で続行します）: {e}"
        )
        return data

    logger.error(
        f"{path.name} を {bak.name} の内容で復旧しました"
        f"（壊れたファイルは {broken.name} として保存）。"
        f"最後の保存内容が失われている可能性があります"
    )
    return data
