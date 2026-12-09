# NMOS Controller

ST 2110 / NMOS (AMWA IS-04, IS-05準拠) のコントローラーです。FastAPI製の
WebGUI + REST API + WebSocketで、NMOS-RDS(Registration & Discovery
System)と連携してSender/Receiverの接続(TAKE/LEAVE)を制御します。

Ubuntu Server上でsystemdサービスとして常時稼働させ、GitHubからの
`git pull` + サービス再起動で更新する運用を想定しています。

## システム概要

- **言語/フレームワーク**: Python 3 + FastAPI + Uvicorn
- **エントリーポイント**: `main.py`(`data/config.json` の `server.host` /
  `server.port` を読み込んで `uvicorn.run()` を実行)
- **IS-04連携** (`is04.py`): NMOS-RDSのQuery APIをHTTP GETで取得し、
  WebSocketでリアルタイム更新を受信
- **IS-05連携** (`is05.py`): Receiver/DeviceのIS-05エンドポイントに対して
  `PATCH /staged` を送信し、TAKE/LEAVEを実行
- **システム設定** (`control.py`): ネットワーク設定変更、再起動/
  シャットダウン、NMOS-RDSのDocker状態確認、番組ファイル(Join/Leave一括
  制御)など
- **GUI**: `static/gui1`(メイン操作画面)、`static/gui2`(パネル画面)、
  `static/system_gui`(システム設定)、`static/node_gui`(IS-04ノード登録)

### WebGUIの画面構成

`http://<サーバー>/` を開くと、1つのブラウザタブの中で
「Control」「Node GUI」「System」の3画面をタブで切り替えられます
(枠ページ `static/gui1/index.html` が各画面をiframeで表示)。

| タブ | 画面 | 備考 |
|---|---|---|
| Control | `static/gui1/control.html` | メイン操作画面(Source/DestinationのTAKE/LEAVE) |
| Node GUI | `/node/` | IS-04リソースの閲覧・素材登録 |
| System | `/system/` | 番組ファイル・パネル・SDP・RESTトリガー・システム設定 |

- 表示中のタブはURL末尾(`#control` / `#node` / `#system`)に保持され、
  リロードしても同じタブが開きます。
- Controlタブに戻ると、Node GUI/Systemでの素材登録・編集を反映するため
  Control画面を再読み込みします。Node GUI/Systemタブを開いたときは、
  一覧のみを読み直します(絞り込みや開いているタブ等は保持)。
- ダウンロード失敗時のエラー表示などで画面が本来のページ以外に
  置き換わった場合は、そのタブを押すと本来のページを読み込み直します。
- タブ行の右端にバージョン(例: `Ver1.7.0`)を表示します。バージョンを
  上げるときは `static/gui1/index.html` の表記を書き換え、Gitにも同じ
  名前のタグ(例: `v1.7.0`)を付けます。
- GUI②(パネル画面 `/panel/{panel_id}/`)はタブレット等での単独表示用の
  ため、従来どおり別ページです。

### Control画面の操作モード

ヘッダー右側の「モード [TAKE][Direct]」で切り替えます。画面を開くたびに
TAKEモードから始まります(安全のため選択したモードは記憶しません)。

- **TAKEモード**: Source/Destinationを選択(順不同)し、中央のTAKEボタンで実行。
- **Directモード**: Source/Destinationの両方を選択した時点で即実行
  (中央のモード表示が水色で点灯し、TAKEボタンは押せなくなります)。
  実行後はDestinationを選択したままSourceのみ解除されるため、同じ
  DestinationへSourceを1クリックで次々に切り替えられます。選択中の
  Destination、またはSource/Destinationペイン内の空欄部をクリックすると
  選択を解除します。実行中と実行直後0.5秒間のクリック(ダブルクリック
  による二重実行防止)、およびカード並べ替えのドラッグ直後のクリックは
  無視します。
- LEAVEはどちらのモードでも、Destinationのみを選択してLEAVEボタンで実行します。
- **接続中Sourceのハイライト**(両モード共通): Destinationを選択している間、
  そのDestinationに現在接続されているSourceを水色の点線枠で表示します
  (選択中Sourceの緑の枠とは別表示。そのSource自体を選択した場合は選択中の
  表示を優先)。Destinationがエラー・オフライン・未接続の場合、および接続先の
  IDが記録されていない場合(番組ロードでSDP素材を接続した場合など)は
  表示しません。
- **種別の表示**: カードには種別(V1/A1/ANC等)を表示せず、VIDEO/AUDIO/
  ANCILLARYの各欄の背景にごく薄い色(緑/オレンジ/紫)を付けて区別します。

### Control画面のレイアウト変更(v1.6.0〜)

ヘッダー右側の「レイアウト変更」ボタンを押すとレイアウト変更中になり
(ボタンがオレンジに点灯し、ペインが点線枠で囲まれます)、もう一度押すと
終わります。画面を開くたびにふだんのモードから始まります。

- カードの並べ替えと、各欄の下端のドロップゾーンへのドラッグによる新しい
  行の作成は、レイアウト変更中だけ行えます(ドロップゾーンもレイアウト
  変更中だけ表示します)。並べ替えはドロップした時点で保存されます。
- レイアウト変更中は、カードを押しても選択・TAKE・Directの実行は
  行いません(TAKE/LEAVEボタンも押せません)。開始・終了時に選択は
  解除されます。
- 右クリックメニュー(ラベルの変更・削除)は、どちらのモードでも使えます。

### オペレータGUI(GUI②)

- **ロック**: ヘッダー右上の枠を1秒長押しすると解除されます(押している間、
  左から緑色が満ちます。途中で離す・枠の外へずれると中止)。解除中は枠を
  タップするとロックします。
- **ボタン**: Destinationは名前(オレンジ)と接続中のSource名(白)、Sourceは
  名前(緑)のみを表示します(V/A/ANCの個別表示はありません)。Sourceの長い
  名前は2行に折り返し、Destinationの長い名前は1行に収まるよう文字を
  少し小さくします。
- **Destination**: 右端で折り返して表示します。初期値は2行分で、
  はみ出す行はDestinationエリア内を縦スクロールします(画面全体は
  スクロールしません)。
- **Destinationの高さ(v1.7.0〜)**: DestinationとSourceの境目を上下に
  ドラッグすると高さを変えられ、離すと一番近い行の区切りにそろいます。
  1行分から、全部の行が見える高さまで(Sourceが最低1行見える範囲)
  です。ロック中は変えられません。
  - 変更はその端末の表示だけで、他の端末には影響しません。画面を
    開き直すかリロードすると2行に戻ります(レイアウトやパネルの保存に
    よる自動の再読み込みでは、変えた高さを保ちます)。
- **接続中Sourceのハイライト**: Destinationを選択している間、そのDestinationに
  現在接続されているSourceを緑の枠で表示します。Destinationが監視する
  V/A/ANCのすべてが同じSourceと一致する場合のみ対象です(部分一致は対象外)。
- **改行(v1.6.0〜)**: Destination・Sourceとも、ボタンの並びの好きな位置で
  改行できます。画面の幅に関係なく、改行の位置で次の行に移ります。
  先頭に置いた改行や、続けて置いた改行は、空いた行(約20px)になります。
  - オペレータGUI: 「レイアウト変更」中に、見出し(DESTINATION/SOURCE)の
    横に出る「↵ 改行」をボタンの間へドラッグします。置いた改行は点線と
    「↵ 改行 ×」で表示され、ドラッグで移動、×で削除できます。保存を
    押すと確定します。
  - System画面のパネル編集: 「＋ ↵ 改行」で末尾に追加され、点線の
    「↵ 改行」の行として表示されます。⠿で並べ替え、🗑で削除できます。
  - データ上は、パネルの `sources` / `destinations` の並びの中の
    `{"type": "break"}` の行です。パネル一覧の件数には含めません。
- **素材の選択(System画面のパネル編集・v1.6.0〜)**: Video/Audio/ANCの
  選択欄は、文字を入力して候補を絞り込めます。大文字・小文字は区別せず、
  スペースで区切った語をすべて含む素材(ラベル)に絞ります。先頭の
  「── Leave」「── None」は常に候補に残ります。↑↓で候補を移動し、
  Enterで決定(未選択なら絞り込みで残った最初の素材)、Escで取り消し
  ます。候補を選ばずに欄から離れると元の選択に戻ります。

### 安定性のための仕組み(v1.3.0〜)

- **画面への配信**: 各画面は接続時に画面の種類を名乗り(`/ws/gui?view=
  control|node|system|panel`)、サーバーはその画面が使う情報だけを送り
  ます(Control画面へは機器情報のIDのみ、System画面へはRDS接続状態のみ
  等)。全端末へ同時に送り、1台あたり5秒以内に送れない端末(スリープ・
  電波切れ等で応答しない端末)は切断します。端末側は3秒後に自動で
  再接続します。これにより、応答しない端末が1台あっても他の端末の
  画面更新やTAKEの応答が止まりません。
- **機器情報の更新**: RDSからの変更通知は0.5秒ごとにまとめ、最新の
  状態を1回だけ送ります(オンライン表示の反映は最大0.5秒遅れます)。
  WebSocketの圧縮は使いません(圧縮処理の間、他の処理が待たされるため)。
- **ファイルの保存**: `database.json`・`config.json`・番組ファイルは、
  一時ファイルに書き込んでから一瞬で差し替える方式で保存します。
  書き込み中の電源断等で途中で止まっても元のファイルが残ります。
  `database.json` と `config.json` は保存のたびに直前の版を `*.bak` と
  して1世代残し、起動時や読み込み時に本体が壊れていて読めない場合は
  `*.bak` から自動で復旧します(壊れたファイルは `*.broken-日時` として
  残し、ERRORログに記録します)。
  なお、RDS側の `registry.json` はDockerコンテナへファイル単体で
  マウントされているため、差し替え方式は使わず従来どおり上書きします。
- **ログ**: 日付が変わると新しい `YYYY-MM-DD.log` に切り替えます。最後の
  書き込みから保存期間(既定90日、`log.retention_days`)を過ぎたログは
  起動時と日付の切り替え時に削除します。System画面のログ表示は
  ファイルの末尾から必要な分だけを読みます。
- **自動再起動**: systemdユニットは `Restart=always` で、どのような
  終了でも5秒後に再起動します。自動再起動の回数は
  `systemctl show nmos-controller -p NRestarts` で確認できます。
- **依存パッケージ**: `requirements.txt` は本番サーバーで動作確認済みの
  バージョンに固定しています。

## 初回デプロイ手順

対象環境: Ubuntu Server、一般ユーザー実行(root不可)。

```bash
# どのディレクトリから実行しても構わない
# (未clone なら ~/nmos-controller に clone、既にあれば pull する)
curl -fsSL https://raw.githubusercontent.com/Panda-Taro/nmos-controller/main/deploy.sh -o deploy.sh
chmod +x deploy.sh
./deploy.sh
```

すでに手動でcloneしている場合は、`~/nmos-controller` の中で
`./deploy.sh` を実行しても同じ結果になります。

`deploy.sh` は以下を順に行います。

1. root実行でないことを確認
2. GitHubから `~/nmos-controller` にclone(既存なら`git pull`)
3. `data/`, `logs/`, `sdp/` を作成
4. `data/config.json` が無ければダミー値で新規作成(既存なら変更しない)
5. Python仮想環境(`venv/`)を作成し `requirements.txt` をインストール
   (`venv/bin/pip` が無い壊れたvenvが残っている場合は削除して再作成)
6. `/etc/netplan/*.yaml` を検出し、そのファイルを`sudo chmod o+r`で
   読み取り可能にする(**sudoが必要**。検証環境向けの簡易対応。
   さらに `nmos_rds.registry_json_path` が指すファイルが存在すれば
   `sudo chmod o+rw` で読み書き可能にする。
   後述「ネットワーク設定変更(netplan)の仕組み」参照)
7. netplan反映用ラッパースクリプト
   (`/usr/local/bin/nmos-apply-netplan.sh`)を配置(**sudoが必要**)
8. systemdユニットファイルの `{{ACCOUNT_NAME}}` を実行ユーザー名に
   置換して `/etc/systemd/system/nmos-controller.service` に配置
   (**sudoが必要**)
9. sudoers設定ファイルの `{{ACCOUNT_NAME}}` を実行ユーザー名に置換し、
   `visudo -c` で構文チェックの上 `/etc/sudoers.d/nmos-controller` に
   配置(**sudoが必要**)
10. `systemctl daemon-reload && systemctl enable --now nmos-controller`

デプロイ完了後、**`data/config.json` の `rds.host` 等はダミー値のまま**
なので、実環境の値に書き換えてください(次項参照)。

## 更新手順

バージョンアップは自動化していません。人手で以下を実行します。

```bash
cd ~/nmos-controller
git pull
sudo systemctl restart nmos-controller
```

`requirements.txt` が変更された場合は、再起動前に依存パッケージも
更新してください。

```bash
cd ~/nmos-controller
git pull
venv/bin/pip install -r requirements.txt
sudo systemctl restart nmos-controller
```

`deploy/` 配下のテンプレート(systemdユニット、sudoers、netplan
ラッパー)が更新された場合は、`deploy.sh` を再実行してください
(`data/config.json` は既存があれば上書きされません)。

### v1.6.0 から元のバージョンへ戻す場合の注意

v1.6.0 ではオペレータGUIのパネルに改行(`{"type": "break"}` の行)を
保存できるようになりました。改行を置いたまま v1.5.0 以前へ戻すと、
改行がラベルのない空のボタンとして表示されます。戻す前に、System画面の
パネル編集(🗑)またはオペレータGUIのレイアウト変更(×)で改行を
すべて削除して保存してください。改行を使っていなければ、そのまま
戻せます。

### v1.2.0 以前から v1.3.0 への更新

v1.3.0 では `requirements.txt` のバージョン固定と、systemdユニットの
自動再起動設定(`Restart=always`)の変更を含みます。`deploy.sh` は
再実行せず、必要な操作だけを行います。

```bash
cd ~/nmos-controller
cp -a data ~/nmos-data-backup-$(date +%Y%m%d)     # ① data/ のバックアップ
git pull                                            # ② 更新
venv/bin/pip install -r requirements.txt            # ③ 稼働中と同じ版に固定（変更なしの想定）
sudo sed -i 's/^Restart=on-failure/Restart=always/' /etc/systemd/system/nmos-controller.service
sudo systemctl daemon-reload                        # ④ 自動再起動の設定
sudo systemctl restart nmos-controller              # ⑤ 再起動
```

- `data/`(素材ラベル・GUIレイアウト・パネル・番組ファイル・設定)の
  内容は変わりません。データの形式も変えていないため、v1.2.0 へ
  そのまま戻せます。
- 再起動中の数秒間は各画面が切断され、自動で再接続します。
- 各端末の Ctrl+F5 はすぐでなくても構いません(古い画面のままでも
  従来どおり動作します)。

元のバージョンへ戻す場合:

```bash
cd ~/nmos-controller
git checkout v1.2.0
sudo systemctl restart nmos-controller
# 再び最新へ戻すときは: git checkout main && git pull
```

## ディレクトリ構成

```
~/nmos-controller/
├── main.py, control.py, is04.py, is05.py,
│   materials.py, gui2.py, rest_api.py,
│   storage.py, daily_log.py             # アプリケーション本体
├── static/                               # WebGUI(HTML/JS/CSS)
├── deploy/                               # デプロイ用テンプレート
│   ├── nmos-controller.service           # systemdユニット({{ACCOUNT_NAME}}含む)
│   ├── nmos-controller.sudoers           # sudoers設定({{ACCOUNT_NAME}}含む)
│   └── nmos-apply-netplan.sh             # netplan反映ラッパー({{NETPLAN_PATH}}含む)
├── deploy.sh                             # 初回デプロイスクリプト
├── requirements.txt
├── .gitignore
├── README.md
├── venv/                                 # Python仮想環境 ※Git管理外
├── data/                                 # ※Git管理外(deploy.shが作成)
│   ├── config.json                       # 環境依存設定(IP/ポート等)
│   ├── database.json                     # 素材・GUIレイアウト等の運用データ
│   ├── *.json.bak                        # 直前の版(保存時に自動作成。下記参照)
│   └── contents/                         # 保存された番組ファイル
├── logs/                                 # ※Git管理外。日次ログ(YYYY-MM-DD.log)出力先
└── sdp/                                  # ※Git管理外。アップロードされたSDPファイル
```

`data/`, `logs/`, `sdp/` はディレクトリ自体は`deploy.sh`が作成しますが、
**中身はGit管理外**です(`.gitignore`参照)。IPアドレスや放送局内の
運用データなど、公開リポジトリに含めてはならない情報を含むためです。

`data/database.json` はファイルが存在しない場合、`main.py` の
`init_database()` が初回起動時に自動生成します(`deploy.sh`側での
特別な対応は不要)。

## data/config.json の項目説明

`deploy.sh` が初回作成する値はすべて**ダミー**です。運用開始前に
実環境の値へ書き換えてください(WebGUIのシステム設定画面、または
直接編集のいずれでも可。直接編集後は `sudo systemctl restart
nmos-controller` が必要)。

| キー | 説明 | 初回デプロイ時の値 |
|---|---|---|
| `rds.host` | NMOS-RDSのIPアドレス。**要編集** | `192.168.1.100`(ダミー) |
| `rds.registration_port` | RDSのRegistration API ポート | `3210`(既定値) |
| `rds.query_port` | RDSのQuery API ポート | `3211`(既定値) |
| `rds.node_port` | RDSのNode APIポート | `3212`(既定値) |
| `rds.logging_port` | RDSのLogging APIポート | `3213`(既定値) |
| `server.host` | 本サービスのListenアドレス | `0.0.0.0`(固定でよい) |
| `server.port` | 本サービスのListenポート | `80`(要件により固定) |
| `log.directory` | ログ出力先 | `$HOME/nmos-controller/logs` |
| `log.retention_days` | ログの保存期間(日)。**省略可**(省略時90日。自動追記はしない) | (なし) |
| `nmos_rds.registry_json_path` | RDS側`registry.json`のパス | `$HOME/nmos-rds/registry.json` |
| `nmos_rds.compose_directory` | RDSのdocker-composeディレクトリ | `$HOME/nmos-rds` |
| `sdp.directory` | アップロードされたSDPファイルの保存先 | `$HOME/nmos-controller/sdp` |

上記に加えて、`network`(netplanパス・インターフェース名)と
`program`(送信間隔)のキーは**`deploy.sh`では作成しません**。
`main.py` の `init_config()` が初回起動時にOS環境から自動検出・
自動補完します。

## ネットワーク設定変更(netplan)の仕組み

本サービスは非rootユーザーで動作するため、`/etc/netplan/*.yaml` へ
直接書き込むことができません。そのため `control.py` の
`sync_netplan()` は以下の2段階で反映します。

1. 新しい設定内容を一時ファイル(`/tmp/nmos-netplan-new.yaml`)に書き出す
2. `sudo /usr/local/bin/nmos-apply-netplan.sh` を実行し、一時ファイルを
   実際のnetplanパスへコピーさせる

`nmos-apply-netplan.sh` は引数を受け取らず、固定パスの一時ファイルを
固定パスのnetplan設定へcpするだけの単純なスクリプトです。`sudoers`
では、このスクリプト・`reboot`・`shutdown -h now` の3コマンドのみを
個別にNOPASSWD許可しています(ワイルドカードや`ALL`は使用していません)。

また、netplan設定ファイルは通常 `root:root` / `600`(root以外は
読み取り不可)で生成されるため、非rootで動作する本サービスは現在の
IP/GW表示(`GET /api/system/network`)すら読み取れません。**本システムは
検証用途でセキュリティ要件が低いため**、`deploy.sh` が検出したnetplan
ファイルに対して `sudo chmod o+r` を実行し、世界読み取り可能にする
簡易対応をしています(書き込み権限は付与していません)。本番運用に
転用する場合は、より権限を絞った方式(読み取り専用の別ファイルへの
コピー配置など)への見直しを推奨します。

同様に、NMOS-RDS側の `nmos_rds.registry_json_path`(`registry.json`)
についても、`deploy.sh` は存在する場合に限り `sudo chmod o+rw` で
世界読み書き可能にします。現在のNMOS-RDS構成では `compose.yaml` で
`registry.json` を`:ro`(読み取り専用)でコンテナにマウントしており、
RDSのDockerコンテナ自身がこのファイルを書き換えることは無いため、
ホスト側で作成した所有者(`tv-asahi`等)のまま書き込み可能な状態に
なっているのが通常で、**このchmodは本来不要な保険的対応**です。
将来的な構成変更等でroot所有になってしまった場合に備えて残して
あります。NMOS-RDSが本サービスより後にデプロイされ、まだ
`registry.json` が存在しない場合はこのステップはスキップされるため、
NMOS-RDSデプロイ後に手動で`chmod`するか、`deploy.sh`を再実行して
ください。
