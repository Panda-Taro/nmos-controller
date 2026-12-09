// ==========================================
// GUI② オペレータGUI
// ==========================================

// 状態
let panelData       = null;   // パネル設定
let connectionMap   = {};     // 接続状態
let selectedDestId  = null;   // 選択中Dest ID
let isLocked        = true;   // ロック状態
let ws              = null;   // WebSocket

// レイアウト変更モード
let layoutEditMode     = false;
let destSortable       = null;
let sourceSortable      = null;
let layoutEditSnapshot  = null;   // キャンセル用の元の並び順

// ロック解除（長押し）
const UNLOCK_HOLD_MS  = 1000;   // 長押しでロック解除するまでの時間
let unlockHoldTimer   = null;   // 長押し判定タイマー
let lockTapArmed      = false;  // アンロック中のタップ（=ロック）受付中

// Dest表示エリアの最大行数（これを超える分はエリア内を縦スクロール）
const DEST_MAX_ROWS   = 2;

// Destラベルを1行に収めるために縮める文字の大きさの下限（px）
const DEST_LABEL_MIN_PX = 10;

// ==========================================
// 初期化
// ==========================================
document.addEventListener(
    'DOMContentLoaded', async () => {
    const panelId = getPanelIdFromUrl();
    if (!panelId) {
        showError(
            'URLが正しくありません。\n'
            + '/panel/{panel_id} でアクセスしてください。'
        );
        return;
    }

    await loadPanel(panelId);
    initLock();
    initDestScroll();
    connectWebSocket();
});

function getPanelIdFromUrl() {
    const parts =
        location.pathname.split('/');
    // /panel/{panel_id} → parts[2]
    return parts[2] || null;
}

// ==========================================
// パネルデータ取得
// ==========================================
async function loadPanel(panelId) {
    try {
        const resp = await fetch(
            `/api/gui2/panels/${panelId}`
        );
        if (!resp.ok) {
            const err = await resp.json();
            showError(
                `パネルが見つかりません。\n`
                + `(${err.detail || resp.status})`
            );
            return;
        }

        panelData = await resp.json();

        document.title =
            panelData.display_name
            + ' - オペレータGUI';
        document.getElementById(
            'g2-panel-name'
        ).textContent =
            panelData.display_name;

        renderSources();
        renderDests();
        updateLeaveBtn();

    } catch (e) {
        showError(
            `読み込みエラー: ${e.message}`
        );
    }
}

// ==========================================
// WebSocket
// ==========================================
function connectWebSocket() {
    const wsUrl =
        `ws://${location.host}/ws/gui?view=panel`;
    ws = new WebSocket(wsUrl);

    ws.onopen = () => {
        setWsLed(true);
    };

    ws.onclose = () => {
        setWsLed(false);
        setTimeout(connectWebSocket, 3000);
    };

    ws.onerror = () => {
        setWsLed(false);
    };

    ws.onmessage = (e) => {
        try {
            const msg = JSON.parse(e.data);
            if (msg.type === 'connection_map') {
                connectionMap = msg.data || {};
                // レイアウト変更中は並べ替え途中の画面を
                // 描き直さない（保存・キャンセル時に描き直す）
                if (!layoutEditMode) {
                    renderDests();
                    renderSources();
                }
            } else if (
                msg.type === 'gui2_panel_layout_updated'
                && panelData
                && msg.panel_id === panelData.panel_id
            ) {
                // 他クライアント（自分自身も含む）での
                // レイアウト保存を検知し、最新状態を
                // 反映するため画面を再読み込みする
                location.reload();
            }
        } catch (err) {
            console.error(err);
        }
    };
}

function setWsLed(connected) {
    const led =
        document.getElementById('g2-ws-led');
    if (!led) return;
    led.className = 'g2-ws-led '
        + (connected
            ? 'connected'
            : 'disconnected');
}

// ==========================================
// ロック機能
//   ロック中   : 枠を1秒長押しで解除（押している間、左から緑が満ちる。
//                途中で離す・指が枠の外へずれると中止）
//   アンロック中: 枠をタップでロック
// ==========================================
function initLock() {
    const track =
        document.getElementById(
            'g2-lock-track');
    const fill =
        document.getElementById(
            'g2-lock-fill');

    if (!track) return;

    // 満ちる速さを長押し時間と一致させる
    if (fill) {
        fill.style.transitionDuration =
            `${UNLOCK_HOLD_MS}ms`;
    }

    // マウス・タッチ共通（Pointer Events）
    track.addEventListener(
        'pointerdown', onLockPointerDown);
    window.addEventListener(
        'pointermove', onLockPointerMove);
    window.addEventListener(
        'pointerup', onLockPointerUp);
    window.addEventListener(
        'pointercancel', cancelUnlockHold);
    // 長押しで出るメニューを抑止
    track.addEventListener(
        'contextmenu', e => e.preventDefault());
    // 長押し中に別アプリへ切り替わった場合等は中止
    window.addEventListener(
        'blur', cancelUnlockHold);

    // 初期状態: ロック
    applyLock(true);
}

function onLockPointerDown(e) {
    // 左ボタン（タッチ・ペンは0）以外は無視
    if (e.button !== 0) return;
    e.preventDefault();

    if (isLocked) {
        startUnlockHold();
    } else {
        // アンロック中：離したときにロックする
        lockTapArmed = true;
    }
}

function onLockPointerMove(e) {
    if (!unlockHoldTimer && !lockTapArmed) return;
    // 指（カーソル）が枠の外へずれたら中止
    if (!isPointInLockTrack(e.clientX, e.clientY)) {
        cancelUnlockHold();
        lockTapArmed = false;
    }
}

function onLockPointerUp(e) {
    // 1秒経過前に離した → 解除しない
    cancelUnlockHold();

    if (lockTapArmed) {
        lockTapArmed = false;
        if (!isLocked &&
            isPointInLockTrack(e.clientX, e.clientY)) {
            applyLock(true);
        }
    }
}

function isPointInLockTrack(x, y) {
    const track =
        document.getElementById(
            'g2-lock-track');
    if (!track) return false;
    const r = track.getBoundingClientRect();
    return x >= r.left && x <= r.right
        && y >= r.top  && y <= r.bottom;
}

function startUnlockHold() {
    cancelUnlockHold();

    const track =
        document.getElementById(
            'g2-lock-track');
    const label =
        document.getElementById(
            'g2-lock-label');

    track?.classList.add('holding');
    if (label) label.textContent = '解除中…';

    unlockHoldTimer = setTimeout(() => {
        unlockHoldTimer = null;
        track?.classList.remove('holding');
        applyLock(false);
    }, UNLOCK_HOLD_MS);
}

function cancelUnlockHold() {
    if (!unlockHoldTimer) return;
    clearTimeout(unlockHoldTimer);
    unlockHoldTimer = null;

    document.getElementById('g2-lock-track')
        ?.classList.remove('holding');
    const label =
        document.getElementById(
            'g2-lock-label');
    if (label && isLocked) {
        label.textContent = '長押しで解除';
    }
}

function applyLock(locked) {
    isLocked = locked;

    const thumb =
        document.getElementById(
            'g2-lock-thumb');
    const label =
        document.getElementById(
            'g2-lock-label');
    const track =
        document.getElementById(
            'g2-lock-track');
    const overlay =
        document.getElementById(
            'g2-lock-overlay');
    const header =
        document.querySelector('.g2-header');

    if (!thumb || !label || !overlay)
        return;

    const layoutControls =
        document.getElementById(
            'g2-layout-controls');

    if (locked) {
        // ロック状態
        thumb.textContent = '🔒';
        thumb.classList.remove('unlocked');

        label.textContent = '長押しで解除';
        label.classList.remove('unlocked');

        track.classList.remove('unlocked');
        header?.classList.remove('unlocked');

        overlay.classList.add('active');

        // ロック中はレイアウト変更不可
        // （編集中であれば安全に中断する）
        if (layoutEditMode) {
            cancelLayoutEdit();
        }
        layoutControls?.classList.add('hidden');

        selectedDestId = null;
        renderDests();
        renderSources();
        updateLeaveBtn();

    } else {
        // アンロック状態
        thumb.textContent = '🔓';
        thumb.classList.add('unlocked');

        label.textContent = 'タップでロック';
        label.classList.add('unlocked');

        track.classList.add('unlocked');
        header?.classList.add('unlocked');

        overlay.classList.remove('active');

        layoutControls?.classList.remove('hidden');

        renderDests();
        renderSources();
        updateLeaveBtn();
    }
}

// onDestListClick を差し替え
// （背景タップで選択解除）
function onDestListClick(e) {
    // レイアウト変更中は並べ替え途中の画面を描き直さない
    if (layoutEditMode) return;
    if (!e.target.closest('.g2-dest-btn')) {
        selectedDestId = null;
        renderDests();
        renderSources();
        updateLeaveBtn();
    }
}

function onLockOverlayClick() {
    // オーバーレイクリックは何もしない
    // （ロック中はボタン操作を無効化するだけ）
}

// ==========================================
// Source描画
// ==========================================
function renderSources() {
    const list =
        document.getElementById(
            'g2-source-list');
    if (!list || !panelData) return;

    const sources =
        panelData.sources || [];

    // 選択中Destに現在接続されているSource
    const highlightedIds =
        getHighlightedSourceIds();

    list.innerHTML = '';
    sources.forEach((src, i) => {
        if (isBreakItem(src)) {
            list.appendChild(
                buildBreakEl(src, sources, i));
            return;
        }
        const btn =
            document.createElement('button');
        btn.className = 'g2-src-btn';
        btn.dataset.srcId = src.id;

        // ラベル
        const labelEl =
            document.createElement('div');
        labelEl.className = 'g2-src-label';
        labelEl.textContent = src.label;
        btn.appendChild(labelEl);

        // ロック中スタイル
        if (isLocked) {
            btn.classList.add('locked');
        }

        // 選択中Destに接続中のSourceを軽くハイライト
        if (highlightedIds.has(src.id)) {
            btn.classList.add('connected');
        }

        btn.addEventListener(
            'click', () => onSelectSource(src)
        );
        list.appendChild(btn);
    });
}

// ==========================================
// Destination描画
// ==========================================
function renderDests() {
    const list =
        document.getElementById(
            'g2-dest-list');
    if (!list || !panelData) return;

    const dests =
        panelData.destinations || [];

    list.innerHTML = '';
    dests.forEach((dest, i) => {
        if (isBreakItem(dest)) {
            list.appendChild(
                buildBreakEl(dest, dests, i));
            return;
        }
        const btn =
            document.createElement('button');
        btn.className = 'g2-dest-btn';
        btn.dataset.destId = dest.id;

        if (dest.id === selectedDestId) {
            btn.classList.add('selected');
        }
        if (isLocked) {
            btn.classList.add('locked');
        }

        // 行1: Destinationボタンラベル
        const labelEl =
            document.createElement('div');
        labelEl.className = 'g2-dest-label';
        labelEl.textContent = dest.label;
        btn.appendChild(labelEl);

        // 行2: 接続中SourceボタンラベルOR──
        const srcLabelEl =
            document.createElement('div');
        const connSrcLabel =
            getConnectedSourceLabel(dest);
        if (connSrcLabel) {
            srcLabelEl.className =
                'g2-dest-src-label';
            srcLabelEl.textContent =
                connSrcLabel;
        } else {
            srcLabelEl.className =
                'g2-dest-src-label empty';
            srcLabelEl.textContent = '──';
        }
        btn.appendChild(srcLabelEl);

        btn.addEventListener(
            'click',
            (e) => onSelectDest(e, dest)
        );
        list.appendChild(btn);
    });

    fitDestLabels(list);
    updateDestScrollHeight();
}

// ==========================================
// 改行（v1.6.0）
// ==========================================
function isBreakItem(item) {
    return !!item && item.type === 'break';
}

// 改行の要素を作る。先頭の改行や、改行の直後の改行は
// 空いた行（spacer）として高さを持たせる
function buildBreakEl(item, items, index) {
    const el = createBreakEl(item?.id);
    if (index === 0 || isBreakItem(items[index - 1])) {
        el.classList.add('spacer');
    }
    return el;
}

function createBreakEl(id) {
    const el = document.createElement('div');
    el.className = 'g2-break';
    if (id) el.dataset.breakId = id;
    el.innerHTML =
        '<span class="g2-break-tag">↵ 改行</span>'
        + '<button type="button" class="g2-break-del"'
        + ' title="改行を削除">×</button>';
    return el;
}

// Destボタンのラベルが1行に入りきらない場合だけ、
// 入りきるまで文字を少しずつ小さくする（下限 DEST_LABEL_MIN_PX）
function fitDestLabels(list) {
    list.querySelectorAll(
        '.g2-dest-label, .g2-dest-src-label'
    ).forEach(el => {
        el.style.fontSize = '';
        let size = parseFloat(
            getComputedStyle(el).fontSize);
        while (el.scrollWidth > el.clientWidth &&
               size > DEST_LABEL_MIN_PX) {
            size = Math.max(
                size - 0.5, DEST_LABEL_MIN_PX);
            el.style.fontSize = `${size}px`;
        }
    });
}

// ==========================================
// Dest表示エリアの高さ（最大2行）
// ==========================================
function initDestScroll() {
    const scroll =
        document.querySelector('.g2-dest-scroll');
    scroll?.addEventListener(
        'scroll', updateDestMoreBelow,
        { passive: true });
    // 画面幅が変わると行数が変わるため再計算
    window.addEventListener(
        'resize', updateDestScrollHeight);
    updateDestScrollHeight();
}

// ボタンの実際の高さから「2行分」の高さを求め、
// Dest表示エリアの最大の高さとして設定する
// （1〜2行のときは行数に合わせて縮み、3行目以降はエリア内スクロール）
function updateDestScrollHeight() {
    const scroll =
        document.querySelector('.g2-dest-scroll');
    const list =
        document.getElementById('g2-dest-list');
    if (!scroll || !list) return;

    const btn = list.querySelector('.g2-dest-btn');
    if (!btn) {
        scroll.style.maxHeight = '';
        updateDestMoreBelow();
        return;
    }

    const listStyle   = getComputedStyle(list);
    const scrollStyle = getComputedStyle(scroll);
    // 行の間隔はボタンの下余白で取っている
    const rowH =
        btn.getBoundingClientRect().height
        + (parseFloat(getComputedStyle(btn).marginBottom) || 0);

    const maxH =
        rowH * DEST_MAX_ROWS
        + (parseFloat(listStyle.paddingTop)    || 0)
        + (parseFloat(listStyle.paddingBottom) || 0)
        + (parseFloat(scrollStyle.paddingBottom) || 0);

    // 端数で2行ちょうどでもスクロールが出ないよう1px余裕を持たせる
    scroll.style.maxHeight = `${Math.ceil(maxH) + 1}px`;
    updateDestMoreBelow();
}

// 下にまだDestがある（3行目以降が隠れている）ときは薄い影を出す
function updateDestMoreBelow() {
    const scroll =
        document.querySelector('.g2-dest-scroll');
    const pane =
        document.getElementById('g2-dest-pane');
    if (!scroll || !pane) return;
    const moreBelow =
        scroll.scrollTop + scroll.clientHeight
            < scroll.scrollHeight - 2;
    pane.classList.toggle('more-below', moreBelow);
}

// ==========================================
// 接続中SourceボタンラベルOR──
// ==========================================
function getConnectedSourceLabel(dest) {
    const matched = getConnectedSources(dest);
    // 最初に一致したSourceのラベルを表示
    return matched.length ? matched[0].label : null;
}

// Destに現在接続されているSource（Sourcesの行）を返す
//   Destが監視するV/A/ANCの全てが、同じSource行のsenderと
//   一致する場合のみ「接続中」とみなす（部分一致は含めない）
//   同じ組み合わせのSource行が複数ある場合は全て返す
function getConnectedSources(dest) {
    if (!panelData || !dest) return [];

    // "none"でないReceiverを収集
    const categories = [
        {
            recvKey: 'video_receiver_id',
            sendKey: 'video_sender_id'
        },
        {
            recvKey: 'audio_receiver_id',
            sendKey: 'audio_sender_id'
        },
        {
            recvKey: 'anc_receiver_id',
            sendKey: 'anc_sender_id'
        }
    ];

    // 監視対象カテゴリのsender_idを収集
    const connectedSenderIds = [];
    for (const cat of categories) {
        const rid = dest[cat.recvKey];
        if (!rid || rid === 'none') continue;

        const cm = connectionMap[rid];
        const sid =
            cm?.sender_resource_id || null;
        connectedSenderIds.push({
            sendKey: cat.sendKey,
            sid
        });
    }

    // 監視対象が0件
    if (connectedSenderIds.length === 0)
        return [];

    // 1件でもsidがnullなら「──」
    if (connectedSenderIds.some(
        c => !c.sid
    )) return [];

    // 全senderIdがSourcesの同一行と一致するか
    const sources = panelData.sources || [];
    return sources.filter(src =>
        connectedSenderIds.every(c => {
            const srcVal = src[c.sendKey];
            return srcVal === c.sid;
        })
    );
}

// 選択中Destに現在接続されているSourceのIDの集合
// （Dest未選択・ロック中・レイアウト変更中は空）
function getHighlightedSourceIds() {
    const ids = new Set();
    if (!selectedDestId || isLocked
        || layoutEditMode || !panelData) {
        return ids;
    }
    const dest = (panelData.destinations || [])
        .find(d => d.id === selectedDestId);
    getConnectedSources(dest)
        .forEach(src => ids.add(src.id));
    return ids;
}

// ==========================================
// Destination選択
// ==========================================
function onSelectDest(e, dest) {
    e.stopPropagation();
    if (isLocked || layoutEditMode) return;

    if (selectedDestId === dest.id) {
        // 同じDestを再タップで解除
        selectedDestId = null;
    } else {
        selectedDestId = dest.id;
    }

    renderDests();
    renderSources();
    updateLeaveBtn();
}

// ==========================================
// 背景タップで選択解除
// ==========================================
function onDestPaneBgClick(e) {
    if (e.target === e.currentTarget
        || e.target.closest(
            '.g2-dest-btn') === null) {
        if (e.target.closest(
            '.g2-dest-btn') === null) {
            selectedDestId = null;
            renderDests();
            renderSources();
            updateLeaveBtn();
        }
    }
}

// ==========================================
// Source選択 → TAKE実行
// ==========================================
async function onSelectSource(src) {
    if (isLocked || layoutEditMode) return;
    if (!selectedDestId) {
        showToast(
            'Destinationを選択してください',
            'warn'
        );
        return;
    }

    const dest = panelData.destinations
        .find(d => d.id === selectedDestId);
    if (!dest) return;

    await executeTake(src, dest);
}

// ==========================================
// TAKE実行（直列3本）
// ==========================================
async function executeTake(src, dest) {
    const categories = [
        {
            recvKey: 'video_receiver_id',
            sendKey: 'video_sender_id',
            label:   'V'
        },
        {
            recvKey: 'audio_receiver_id',
            sendKey: 'audio_sender_id',
            label:   'A'
        },
        {
            recvKey: 'anc_receiver_id',
            sendKey: 'anc_sender_id',
            label:   'ANC'
        }
    ];

    let hasError = false;

    for (const cat of categories) {
        const receiverId = dest[cat.recvKey];
        const senderId   = src[cat.sendKey];

        // "none" → スキップ
        if (!receiverId
            || receiverId === 'none') {
            continue;
        }

        try {
            if (!senderId
                || senderId === 'leave') {
                // LEAVE
                const resp = await fetch(
                    '/api/connection/leave',
                    {
                        method: 'POST',
                        headers: {
                            'Content-Type':
                                'application/json'
                        },
                        body: JSON.stringify({
                            dest_resource_id:
                                receiverId
                        })
                    }
                );
                if (!resp.ok) {
                    const err =
                        await resp.json();
                    console.error(
                        `LEAVE失敗[${cat.label}]:`,
                        err.detail
                    );
                    hasError = true;
                }

            } else {
                // TAKE
                const resp = await fetch(
                    '/api/connection/take',
                    {
                        method: 'POST',
                        headers: {
                            'Content-Type':
                                'application/json'
                        },
                        body: JSON.stringify({
                            source_resource_id:
                                senderId,
                            dest_resource_id:
                                receiverId
                        })
                    }
                );
                if (!resp.ok) {
                    const err =
                        await resp.json();
                    console.error(
                        `TAKE失敗[${cat.label}]:`,
                        err.detail
                    );
                    hasError = true;
                }
            }

        } catch (e) {
            console.error(
                `TAKE/LEAVE例外[${cat.label}]:`,
                e
            );
            hasError = true;
        }
    }

    if (hasError) {
        showToast(
            '一部の接続に失敗しました', 'error'
        );
    } else {
        showToast(
            `${src.label} → ${dest.label}`,
            'ok'
        );
    }
}

// ==========================================
// LEAVE（選択中Destの全Receiver）
// ==========================================
async function onLeave(e) {
    e.stopPropagation();
    if (isLocked || layoutEditMode) return;
    if (!selectedDestId) return;

    const dest = panelData.destinations
        .find(d => d.id === selectedDestId);
    if (!dest) return;

    const categories = [
        'video_receiver_id',
        'audio_receiver_id',
        'anc_receiver_id'
    ];

    let hasError = false;

    for (const key of categories) {
        const receiverId = dest[key];
        if (!receiverId
            || receiverId === 'none') {
            continue;
        }

        try {
            const resp = await fetch(
                '/api/connection/leave',
                {
                    method: 'POST',
                    headers: {
                        'Content-Type':
                            'application/json'
                    },
                    body: JSON.stringify({
                        dest_resource_id:
                            receiverId
                    })
                }
            );
            if (!resp.ok) hasError = true;

        } catch (e) {
            hasError = true;
        }
    }

    if (hasError) {
        showToast('LEAVE失敗', 'error');
    } else {
        showToast(
            `${dest.label} をLeaveしました`,
            'ok'
        );
    }
}

// ==========================================
// LEAVEボタンの活性/非活性
// ==========================================
function updateLeaveBtn() {
    const btn =
        document.getElementById(
            'g2-leave-btn');
    if (!btn) return;

    if (selectedDestId && !isLocked && !layoutEditMode) {
        btn.classList.remove('disabled');
    } else {
        btn.classList.add('disabled');
    }
}

// ==========================================
// エラー表示
// ==========================================
function showError(msg) {
    const el =
        document.getElementById('g2-error');
    const msgEl =
        document.getElementById('g2-error-msg');
    if (el && msgEl) {
        msgEl.textContent = msg;
        el.style.display = 'flex';
    }
}

// ==========================================
// レイアウト変更モード
// ==========================================
function enterLayoutEditMode() {
    if (isLocked || layoutEditMode || !panelData) return;

    layoutEditMode = true;

    // 元の並び順を保存（キャンセル用）
    layoutEditSnapshot = {
        destinations: (panelData.destinations || [])
            .map(d => ({ ...d })),
        sources: (panelData.sources || [])
            .map(s => ({ ...s }))
    };

    // 選択状態をクリアして再描画
    selectedDestId = null;
    renderDests();
    renderSources();
    updateLeaveBtn();

    document.getElementById('g2-layout-edit-btn')
        .style.display = 'none';
    document.getElementById('g2-layout-save-btn')
        .style.display = '';
    document.getElementById('g2-layout-cancel-btn')
        .style.display = '';

    document.getElementById('g2-dest-pane')
        ?.classList.add('layout-editing');
    document.getElementById('g2-source-pane')
        ?.classList.add('layout-editing');

    const destList   = document.getElementById('g2-dest-list');
    const sourceList = document.getElementById('g2-source-list');

    if (destList && window.Sortable) {
        destSortable = createLayoutSortable(
            destList, 'g2-dest-break-palette', 'g2-dest');
    }
    if (sourceList && window.Sortable) {
        sourceSortable = createLayoutSortable(
            sourceList, 'g2-source-break-palette', 'g2-source');
    }
}

// 並べ替え用のSortableを作る。見出し横の「↵ 改行」つまみは
// 複製してリストへドラッグでき、置いた位置に改行が入る
function createLayoutSortable(list, paletteId, group) {
    const palette = document.getElementById(paletteId);
    const paletteSortable = palette
        ? Sortable.create(palette, {
            group:     { name: group, pull: 'clone', put: false },
            sort:      false,
            draggable: '.g2-break-chip',
            animation: 150
        })
        : null;

    const listSortable = Sortable.create(list, {
        group:      { name: group, pull: false, put: true },
        animation:  150,
        ghostClass: 'g2-sortable-ghost',
        dragClass:  'g2-sortable-drag',
        // ×ボタンはドラッグせず、押したら改行を削除する
        filter:     '.g2-break-del',
        preventOnFilter: true,
        onFilter: (evt) => {
            evt.item?.remove();
        },
        onAdd: (evt) => {
            // 置かれたつまみを改行の要素に差し替える
            evt.item.replaceWith(createBreakEl(null));
        }
    });

    return {
        destroy() {
            paletteSortable?.destroy();
            listSortable.destroy();
        }
    };
}

function exitLayoutEditUI() {
    layoutEditMode = false;

    if (destSortable) {
        destSortable.destroy();
        destSortable = null;
    }
    if (sourceSortable) {
        sourceSortable.destroy();
        sourceSortable = null;
    }

    document.getElementById('g2-dest-pane')
        ?.classList.remove('layout-editing');
    document.getElementById('g2-source-pane')
        ?.classList.remove('layout-editing');

    const editBtn   = document.getElementById('g2-layout-edit-btn');
    const saveBtn   = document.getElementById('g2-layout-save-btn');
    const cancelBtn = document.getElementById('g2-layout-cancel-btn');
    if (editBtn)   editBtn.style.display   = '';
    if (saveBtn)   saveBtn.style.display   = 'none';
    if (cancelBtn) cancelBtn.style.display = 'none';
}

function cancelLayoutEdit() {
    if (!layoutEditMode) return;

    // 元の並び順に戻す
    if (layoutEditSnapshot) {
        panelData.destinations = layoutEditSnapshot.destinations;
        panelData.sources      = layoutEditSnapshot.sources;
    }
    layoutEditSnapshot = null;

    exitLayoutEditUI();

    renderDests();
    renderSources();
    updateLeaveBtn();
}

async function saveLayout() {
    if (!layoutEditMode || !panelData) return;

    // DOM上の現在の並び順を取得し、元データを並び替える
    const destList   = document.getElementById('g2-dest-list');
    const sourceList = document.getElementById('g2-source-list');

    const destMap = new Map(
        (panelData.destinations || []).map(d => [d.id, d])
    );
    const sourceMap = new Map(
        (panelData.sources || []).map(s => [s.id, s])
    );

    // 改行はDOM上の位置どおりに入れる（新しい改行はIDなし→サーバで採番）
    const breakItem = (el) =>
        el.dataset.breakId
            ? { id: el.dataset.breakId, type: 'break' }
            : { type: 'break' };

    const newDestinations = Array.from(destList?.children || [])
        .map(el => el.classList.contains('g2-break')
            ? breakItem(el)
            : destMap.get(el.dataset.destId))
        .filter(Boolean);

    const newSources = Array.from(sourceList?.children || [])
        .map(el => el.classList.contains('g2-break')
            ? breakItem(el)
            : sourceMap.get(el.dataset.srcId))
        .filter(Boolean);

    try {
        const resp = await fetch(
            `/api/gui2/panels/${panelData.panel_id}`,
            {
                method: 'PUT',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({
                    destinations: newDestinations,
                    sources:      newSources
                })
            }
        );

        if (!resp.ok) {
            const err = await resp.json();
            showToast(
                `レイアウト保存エラー: `
                + `${err.detail || resp.status}`,
                'error'
            );
            return;
        }

        panelData.destinations = newDestinations;
        panelData.sources      = newSources;
        layoutEditSnapshot = null;

        exitLayoutEditUI();
        showToast('レイアウトを保存しました', 'ok');
        // 他クライアント（自分自身も含む）への反映は
        // WebSocket経由の gui2_panel_layout_updated
        // 通知を受けて画面リロードされる想定

    } catch (e) {
        showToast(
            `レイアウト保存エラー: ${e.message}`, 'error'
        );
    }
}

// ==========================================
// トースト
// ==========================================
function showToast(message, type = 'ok') {
    document.querySelectorAll('.g2-toast')
        .forEach(t => t.remove());

    const toast =
        document.createElement('div');
    toast.className = `g2-toast ${type}`;
    toast.textContent = message;
    document.body.appendChild(toast);

    requestAnimationFrame(() => {
        toast.classList.add('show');
    });

    setTimeout(() => {
        toast.classList.remove('show');
        setTimeout(
            () => toast.remove(), 300
        );
    }, 3000);
}