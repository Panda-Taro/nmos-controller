# is04.py - IS-04システム（Query API / WebSocket）

import json
import logging
import asyncio
import httpx
import websockets
from datetime import datetime
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

logger = logging.getLogger(__name__)

# ==========================================
# IS-04データストア
# ==========================================
nmos_data = {
    "nodes":     {},
    "devices":   {},
    "senders":   {},
    "receivers": {},
    "sources":   {},
    "flows":     {}
}

# IS-04接続状態
is04_status = {
    "connected":    False,
    "rds_url":      "",
    "last_updated": None,
    "error":        None
}

# ==========================================
# GUIへのWebSocket接続管理
# ==========================================
# 各画面は接続時に /ws/gui?view=... で画面の種類を名乗り、
# サーバーはその画面が使うメッセージだけを送る
#   control : Control画面   … RDS接続状態・機器データ(IDのみ)・接続状態
#   node    : Node GUI      … RDS接続状態・機器データ(全データ)
#   system  : System画面    … RDS接続状態
#   panel   : オペレータGUI … 接続状態・パネル更新通知
#   指定なし（古い画面のキャッシュ等）… すべて（従来どおり）
GUI_VIEW_MESSAGES = {
    "control": {"is04_status", "nmos_data", "connection_map"},
    "node":    {"is04_status", "nmos_data"},
    "system":  {"is04_status"},
    "panel":   {"connection_map", "gui2_panel_layout_updated"},
}
GUI_VIEW_ALL = "all"

# 1クライアントへの送信がこの秒数以上進まない場合は、その端末を切断する
# （応答しない端末が1台あっても、他の端末への配信やTAKEの応答を
#   待たせないため。端末側は切断されると3秒後に自動で再接続する）
GUI_SEND_TIMEOUT = 5.0

# 機器データ(nmos_data)の配信をまとめる間隔（秒）
# RDSからの変更通知のたびに全データを送るのではなく、
# この間隔の間に来た変更をまとめて最新の状態を1回だけ送る
NMOS_BROADCAST_INTERVAL = 0.5


class GuiClient:
    """GUIのWebSocket接続1本分"""
    __slots__ = ("websocket", "view", "host")

    def __init__(self, websocket: WebSocket, view: str, host: str):
        self.websocket = websocket
        self.view      = view
        self.host      = host


gui_clients: list[GuiClient] = []

# 実行中の補助タスク（参照を保持し、終了時に止める）
_background_tasks: set[asyncio.Task] = set()

router = APIRouter()

# ==========================================
# RDS Query APIからデータ取得
# ==========================================
async def fetch_nmos_data(
    rds_host: str, query_port: int
):
    """RDSから全リソースをページネーション対応で並列取得"""
    base_url  = (
        f"http://{rds_host}:{query_port}"
        f"/x-nmos/query/v1.3"
    )
    resources = [
        "nodes", "devices", "senders",
        "receivers", "sources", "flows"
    ]

    async def fetch_one(
        client: httpx.AsyncClient,
        resource: str
    ):
        try:
            all_items = []
            url = (
                f"{base_url}/{resource}/"
                f"?paging.limit=100"
                f"&paging.order=update"
            )

            while url:
                response = await client.get(url)
                response.raise_for_status()
                items = response.json()

                if not items:
                    break

                all_items.extend(items)

                prev_url    = None
                link_header = response.headers.get(
                    "Link", "")
                if link_header:
                    for part in \
                            link_header.split(","):
                        part = part.strip()
                        if 'rel="prev"' in part:
                            start = part.find("<")
                            end   = part.find(">")
                            if start != -1 \
                                    and end != -1:
                                prev_url = part[
                                    start + 1:end]
                            break

                paging_limit = int(
                    response.headers.get(
                        "X-Paging-Limit", 100))

                if prev_url \
                        and len(items) \
                        >= paging_limit:
                    url = prev_url
                else:
                    url = None

            # IDで重複排除
            seen         = set()
            unique_items = []
            for item in all_items:
                if item["id"] not in seen:
                    seen.add(item["id"])
                    unique_items.append(item)

            nmos_data[resource] = {
                item["id"]: item
                for item in unique_items
            }
            logger.info(
                f"IS-04: {resource} を "
                f"{len(unique_items)} 件取得しました"
            )

        except Exception as e:
            logger.error(
                f"IS-04: {resource} 取得エラー: {e}"
            )

    # ==========================================
    # 6リソースを並列取得
    # ==========================================
    async with httpx.AsyncClient(
        timeout=10.0
    ) as client:
        await asyncio.gather(*[
            fetch_one(client, resource)
            for resource in resources
        ])

# ==========================================
# RDS WebSocket接続・監視
# ==========================================
async def connect_rds_websocket(
    rds_host: str, query_port: int
):
    """RDSのWebSocketに接続してリアルタイム更新を受信"""

    while True:
        try:
            logger.info(
                f"IS-04: RDS WebSocketに接続中... "
                f"{rds_host}:{query_port}"
            )

            # まず全データをHTTPで取得
            await fetch_nmos_data(rds_host, query_port)
            is04_status["connected"]    = True
            is04_status["rds_url"]      = \
                f"http://{rds_host}:{query_port}"
            is04_status["error"]        = None
            is04_status["last_updated"] = \
                datetime.now().isoformat()

            # GUIにステータスを通知
            await broadcast_to_gui({
                "type": "is04_status",
                "data": is04_status
            })

            # 機器データの配信とIS-05のconnectionMap更新（まとめて実行）
            request_nmos_broadcast()

            # IS-04 WebSocket：2段階接続
            base_url  = (
                f"http://{rds_host}:{query_port}"
                f"/x-nmos/query/v1.3"
            )
            resources = [
                "nodes", "devices", "senders",
                "receivers", "sources", "flows"
            ]

            ws_urls = []
            async with httpx.AsyncClient(
                timeout=10.0
            ) as client:
                for resource in resources:
                    sub_req = {
                        "max_update_rate_ms": 100,
                        "resource_path":
                            f"/{resource}",
                        "params":  {},
                        "persist": True,
                        "secure":  False
                    }
                    try:
                        resp = await client.post(
                            f"{base_url}/subscriptions",
                            json=sub_req
                        )
                        if resp.status_code in [
                            200, 201
                        ]:
                            sub_data = resp.json()
                            ws_href  = sub_data.get(
                                "ws_href", "")
                            if ws_href:
                                ws_urls.append(
                                    (resource, ws_href)
                                )
                                logger.info(
                                    f"IS-04: {resource}"
                                    f" サブスクリプション"
                                    f"作成: {ws_href}"
                                )
                    except Exception as e:
                        logger.error(
                            f"IS-04: {resource} "
                            f"サブスクリプション"
                            f"作成失敗: {e}"
                        )

            if not ws_urls:
                raise Exception(
                    "サブスクリプションURLが"
                    "取得できません"
                )

            logger.info(
                f"IS-04: {len(ws_urls)}件の"
                f"WebSocketに接続します"
            )

            # 定期再取得タスクを並行実行
            # （1回失敗しても止めずに次の周期で再実行する）
            async def periodic_refresh():
                while True:
                    await asyncio.sleep(30)  # 10 → 30秒
                    try:
                        logger.info(
                            "IS-04: 定期データ再取得..."
                        )
                        await fetch_nmos_data(
                            rds_host, query_port)
                        is04_status["last_updated"] = \
                            datetime.now().isoformat()
                        # 機器データの配信とIS-05のconnectionMap更新
                        request_nmos_broadcast()
                    except asyncio.CancelledError:
                        raise
                    except Exception as e:
                        logger.error(
                            f"IS-04: 定期データ再取得エラー: {e}"
                        )

            refresh_task = asyncio.create_task(
                periodic_refresh()
            )

            # ==========================================
            # 6リソース分のWebSocketを全て並行して購読する
            # （以前は ws_urls[0](nodes) のみに接続しており、
            # senders等の削除イベントを取りこぼしていた）
            # ==========================================
            listen_tasks = [
                asyncio.create_task(
                    listen_to_subscription(
                        resource, ws_url
                    )
                )
                for resource, ws_url in ws_urls
            ]

            try:
                # いずれか1本でも終了（切断/例外）したら
                # 残りを打ち切り、全体を再接続する
                done, pending = await asyncio.wait(
                    listen_tasks,
                    return_when=asyncio.FIRST_COMPLETED
                )
                for task in pending:
                    task.cancel()
                for task in done:
                    exc = task.exception()
                    if exc:
                        raise exc
                raise ConnectionError(
                    "IS-04 WebSocket接続が切断されました"
                )
            finally:
                refresh_task.cancel()
                for task in listen_tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(
                    refresh_task, *listen_tasks,
                    return_exceptions=True
                )

        except Exception as e:
            is04_status["connected"]    = False
            is04_status["error"]        = str(e)
            is04_status["last_updated"] = \
                datetime.now().isoformat()
            logger.error(
                f"IS-04: RDS接続エラー: {e}")

            await broadcast_to_gui({
                "type": "is04_status",
                "data": is04_status
            })

            logger.info(
                "IS-04: 5秒後に再接続します...")
            await asyncio.sleep(5)

# ==========================================
# 1リソースタイプ分のsubscription WebSocket購読
# ==========================================
async def listen_to_subscription(
    resource: str, ws_url: str
):
    """
    1リソースタイプ(nodes/devices/senders/receivers/
    sources/flows)分のsubscription WebSocketに接続し、
    切断されるまでメッセージを処理し続ける
    """
    async with websockets.connect(
        ws_url,
        ping_interval=20,
        ping_timeout=10
    ) as ws:
        logger.info(
            f"IS-04: {resource} WebSocket接続成功"
        )
        async for message in ws:
            try:
                data = json.loads(message)
                # 購読は種類ごとに分けているので、
                # この購読の種類をそのまま渡す
                await handle_ws_message(data, resource)
            except Exception as e:
                logger.error(
                    f"IS-04: {resource} "
                    f"WS処理エラー: {e}"
                )

# ==========================================
# IS-05へのイベント通知
# ==========================================
async def notify_is05_nmos_updated():
    """
    IS-04データ更新時に IS-05 の
    connectionMap更新を呼び出す
    循環インポートを避けるため
    関数内でインポートする
    """
    try:
        from is05 import on_nmos_data_updated
        await on_nmos_data_updated()
    except Exception as e:
        logger.error(
            f"IS-04: IS-05通知エラー: {e}"
        )

# ==========================================
# WebSocketメッセージ処理
# ==========================================
async def handle_ws_message(
    data: dict,
    subscription_resource: str | None = None
):
    """
    RDSからのWebSocketメッセージを処理する

    subscription_resource: この通知を受け取った購読の種類
      （nodes/devices/senders/receivers/sources/flows）
      購読は種類ごとに分けているので、通知の中身はすべてこの種類。
      （以前は中身の項目から推測しており、sender等の通知が
        nodes として記録されていた）
    """
    try:
        if "grain" in data:
            grain = data["grain"]
            grain_type = resolve_grain_resource_type(
                subscription_resource, grain)
            if "data" in grain:
                for item in grain["data"]:
                    if "post" in item \
                            and item["post"]:
                        resource = item["post"]
                        resource_id   = \
                            resource.get("id")
                        resource_type = grain_type or \
                            detect_resource_type(
                                resource)
                        if resource_type \
                                and resource_id:
                            nmos_data[
                                resource_type
                            ][resource_id] = resource
                            logger.info(
                                f"IS-04: "
                                f"{resource_type} "
                                f"更新: {resource_id}"
                            )

                    if "pre" in item \
                            and not item.get("post"):
                        resource = item["pre"]
                        resource_id   = \
                            resource.get("id")
                        resource_type = grain_type or \
                            detect_resource_type(
                                resource)
                        if resource_type \
                                and resource_id:
                            nmos_data[
                                resource_type
                            ].pop(resource_id, None)
                            logger.info(
                                f"IS-04: "
                                f"{resource_type} "
                                f"削除: {resource_id}"
                            )

        is04_status["last_updated"] = \
            datetime.now().isoformat()

        # 機器データの配信とIS-05のconnectionMap更新
        # （0.5秒以内の変更はまとめて1回にする。ここでは配信の完了を
        #   待たないので、RDSからの次の通知をすぐ受け取れる）
        request_nmos_broadcast()

    except Exception as e:
        logger.error(
            f"IS-04: メッセージ処理エラー: {e}"
        )

def resolve_grain_resource_type(
    subscription_resource: str | None,
    grain: dict
) -> str | None:
    """
    変更通知(grain)のリソースの種類を決める
      1. 購読の種類（通常はこれで決まる）
      2. grain の topic（例: "/senders/"）
      どちらでも決まらなければ None
      （呼び出し側で項目ごとの推測 detect_resource_type に任せる）
    """
    if subscription_resource in nmos_data:
        return subscription_resource
    topic = grain.get("topic")
    if isinstance(topic, str):
        name = topic.strip("/").split("/")[0]
        if name in nmos_data:
            return name
    return None

def detect_resource_type(
    resource: dict
) -> str | None:
    """
    リソースの中身から種類を推測する
    （購読の種類も topic も分からない場合の予備。
      sender等にも description があるため、
      正確には判定できない）
    """
    if "node_id" not in resource \
            and "description" in resource:
        return "nodes"
    elif "node_id" in resource \
            and "senders" in resource:
        return "devices"
    elif "flow_id" in resource:
        return "senders"
    elif "subscription" in resource:
        return "receivers"
    elif "device_id" in resource \
            and "format" in resource \
            and "grain_rate" in resource:
        return "flows"
    elif "device_id" in resource \
            and "format" in resource:
        return "sources"
    return None

# ==========================================
# GUIへのブロードキャスト
# ==========================================
def _message_variant(view: str, msg_type: str) -> str | None:
    """
    その画面へ送る形を返す
      None   : 送らない（その画面では使わないメッセージ）
      "ids"  : 機器データのIDのみ（Control画面のオンライン判定用）
      "full" : そのまま
    """
    if view == GUI_VIEW_ALL:
        return "full"
    allowed = GUI_VIEW_MESSAGES.get(view)
    if allowed is None or msg_type not in allowed:
        return None
    if msg_type == "nmos_data" and view == "control":
        return "ids"
    return "full"


def _ids_only_nmos_message(message: dict) -> dict:
    """
    Control画面向けの機器データ
    （Control画面は senders / receivers に resource_id が
      あるかどうかだけでオンライン判定しているため、IDのみ送る）
    """
    data = message.get("data") or {}
    return {
        "type": "nmos_data",
        "data": {
            "senders":   {rid: True for rid in data.get("senders", {})},
            "receivers": {rid: True for rid in data.get("receivers", {})}
        }
    }


def _message_text(message: dict, variant: str) -> str:
    body = _ids_only_nmos_message(message)         if variant == "ids" else message
    return json.dumps(body, ensure_ascii=False)


async def _send_to_client(client: GuiClient, text: str) -> bool:
    """
    1クライアントへ送信する。GUI_SEND_TIMEOUT 秒以内に送れなければ
    False を返す（切断済みの場合も False）
    """
    try:
        await asyncio.wait_for(
            client.websocket.send_text(text),
            GUI_SEND_TIMEOUT
        )
        return True
    except asyncio.TimeoutError:
        logger.warning(
            f"GUI WebSocket: {client.host}({client.view}) への送信が"
            f"{GUI_SEND_TIMEOUT:g}秒以上進まないため切断します"
        )
        return False
    except Exception:
        return False


async def broadcast_to_gui(message: dict):
    """
    接続中のGUIクライアントへメッセージを送る
    ・画面の種類ごとに、その画面が使うメッセージだけを送る
    ・全クライアントへ同時に送り、1台あたり GUI_SEND_TIMEOUT 秒で
      打ち切る（応答しない端末が1台あっても全体が止まらない）
    """
    if not gui_clients:
        return

    msg_type = message.get("type")
    texts: dict[str, str] = {}    # 形ごとに1回だけ文字列化する
    targets: list[tuple[GuiClient, str]] = []

    # 送信中(await中)に他の処理が gui_clients を増減させても
    # 影響を受けないよう、コピーに対して送信する
    for client in list(gui_clients):
        variant = _message_variant(client.view, msg_type)
        if variant is None:
            continue
        if variant not in texts:
            texts[variant] = _message_text(message, variant)
        targets.append((client, texts[variant]))

    if not targets:
        return

    results = await asyncio.gather(*[
        _send_to_client(client, text)
        for client, text in targets
    ])

    # 送れなかったクライアントを除外・切断
    for (client, _), ok in zip(targets, results):
        if not ok:
            _drop_gui_client(client)


def _remove_gui_client(client: GuiClient) -> bool:
    """
    gui_clients から除外する（既に除外済みなら何もしない）
    除外した場合 True を返す
    """
    for i, c in enumerate(gui_clients):
        if c is client:
            del gui_clients[i]
            return True
    return False


def _spawn(coro) -> asyncio.Task:
    """補助タスクを起動し、終わるまで参照を保持する"""
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


def _drop_gui_client(client: GuiClient):
    """一覧から外し、接続を閉じる（閉じる処理は待たない）"""
    if _remove_gui_client(client):
        _spawn(_close_quietly(client.websocket))


async def _close_quietly(websocket: WebSocket):
    try:
        await asyncio.wait_for(websocket.close(), 1.0)
    except Exception:
        pass


# ==========================================
# 機器データ(nmos_data)の配信（まとめて送る）
# ==========================================
_nmos_dirty = False
_nmos_broadcast_task: asyncio.Task | None = None


def request_nmos_broadcast():
    """
    機器データの配信を予約する。
    NMOS_BROADCAST_INTERVAL 秒の間に来た変更はまとめて、最新の状態を
    1回だけ送る。IS-05の接続状態の確認（notify_is05_nmos_updated）も
    同じタイミングで1回だけ行う。
    呼び出し側は配信の完了を待たない。
    """
    global _nmos_dirty, _nmos_broadcast_task
    _nmos_dirty = True
    if _nmos_broadcast_task is None or _nmos_broadcast_task.done():
        _nmos_broadcast_task = asyncio.create_task(
            _nmos_broadcast_loop()
        )


async def _nmos_broadcast_loop():
    global _nmos_dirty
    # 配信中に新しい変更が来た場合は、もう1周して最新の状態を送る
    while _nmos_dirty:
        await asyncio.sleep(NMOS_BROADCAST_INTERVAL)
        _nmos_dirty = False
        try:
            await broadcast_to_gui({
                "type": "nmos_data",
                "data": nmos_data
            })
            await notify_is05_nmos_updated()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"IS-04: 機器データ配信エラー: {e}")


async def stop_background_tasks():
    """終了時に補助タスクを止める"""
    tasks = [
        t for t in [_nmos_broadcast_task, *_background_tasks]
        if t is not None and not t.done()
    ]
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)

# ==========================================
# APIエンドポイント
# ==========================================
@router.get("/api/is04/status")
async def get_is04_status():
    return is04_status

@router.get("/api/is04/nodes")
async def get_nodes():
    return list(nmos_data["nodes"].values())

@router.get("/api/is04/devices")
async def get_devices():
    return list(nmos_data["devices"].values())

@router.get("/api/is04/senders")
async def get_senders():
    return list(nmos_data["senders"].values())

@router.get("/api/is04/receivers")
async def get_receivers():
    return list(nmos_data["receivers"].values())

@router.get("/api/is04/sources")
async def get_sources():
    return list(nmos_data["sources"].values())

@router.get("/api/is04/flows")
async def get_flows():
    return list(nmos_data["flows"].values())

@router.get("/api/is04/all")
async def get_all():
    return {
        "status": is04_status,
        "data":   nmos_data
    }

# ==========================================
# GUI①向けWebSocketエンドポイント
# ==========================================
@router.websocket("/ws/gui")
async def websocket_gui(websocket: WebSocket):
    await websocket.accept()

    # 画面の種類（/ws/gui?view=...）。指定なし・不明は従来どおり全部送る
    view = websocket.query_params.get("view", "")
    if view not in GUI_VIEW_MESSAGES:
        view = GUI_VIEW_ALL
    host = websocket.client.host if websocket.client else "?"
    client = GuiClient(websocket, view, host)

    gui_clients.append(client)
    logger.info(
        f"GUI WebSocket接続({view}): "
        f"現在{len(gui_clients)}クライアント接続中"
    )

    try:
        # 接続直後に現在の状態を送る（その画面が使うものだけ）
        from is05 import connection_map
        initial_messages = [
            {"type": "is04_status",    "data": is04_status},
            {"type": "nmos_data",      "data": nmos_data},
            {"type": "connection_map", "data": connection_map},
        ]
        for message in initial_messages:
            variant = _message_variant(view, message["type"])
            if variant is None:
                continue
            if not await _send_to_client(
                client, _message_text(message, variant)
            ):
                return   # 送れない場合は終了（finallyで除外）

        while True:
            await websocket.receive_text()

    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.warning(f"GUI WebSocketエラー: {e}")
    finally:
        # どのような切断でも必ず一覧から除外する
        _remove_gui_client(client)
        logger.info(
            f"GUI WebSocket切断({view}): "
            f"残り{len(gui_clients)}クライアント接続中"
        )

@router.get("/api/is04/sdp")
async def get_sdp(url: str):
    try:
        async with httpx.AsyncClient(
            timeout=10.0
        ) as client:
            response = await client.get(url)
            response.raise_for_status()
            from fastapi.responses import PlainTextResponse
            return PlainTextResponse(response.text)
    except Exception as e:
        logger.error(f"SDP取得エラー: {url} - {e}")
        from fastapi import HTTPException
        raise HTTPException(
            status_code=502,
            detail=f"SDP取得失敗: {str(e)}"
        )