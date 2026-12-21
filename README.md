# Go2 Remote

### 別のWindows PCから操作する

WindowsのOpenSSHクライアントを用意し、PCをGo2と同じTP-LinkのWi-Fiにつなぐか、有線で直結してください。Go2の電源を入れ、このリポジトリをクローンするかZIPを展開し、フォルダ先頭の **Setup-Go2.cmd** を一度だけダブルクリックします。初回はPCごとのSSH鍵を作成し、Go2の `unitree` ログインパスワードで公開鍵を登録します。鍵にパスフレーズを設定した場合はWindowsのssh-agentに読み込んでください。

次回からはデスクトップの **Go2 遠隔操作** をダブルクリックし、「操作画面を開く」を押します。ショートカットは展開したフォルダを参照するため、そのフォルダは残してください。フォルダを移した場合は初回設定を再実行できます。設定済みのこのノートPCはそのまま使用できます。

- [保存済み点群・RGBの同期ビューアーとオフライン配布](viewers/pointcloud/README.md)
- [公開ビューアーをブラウザーで開く（ログイン不要）](https://sakamotorui0321.github.io/go2-experiment-viewer/) — 2026-10-16静岡実験の3・4・6回目。RGB・点群データを公開しています。初回読み込みは測定ごとに数十MBあります。

**2026-10-16：GO2への直接接続、動画録画、ROS 2 bag記録と隔離再生を追加し、実機で確認しました。** [更新・接続・保存形式の手順](docs/direct-recording.md)。後日の更新は `deploy/update-go2.ps1`、直接接続は `Start-Go2-Direct.cmd`。以下のデスクトップ経由の手順も引き続き利用できます。

Go2搭載PCに配置する遠隔閲覧アプリです。既存の前面カメラとRealSenseの配信を、1つの大きな画面で切り替えて表示します。Python 3.8以降の標準ライブラリだけで起動できます。

**2026年10月1日夜：長押しの前後・横移動・旋回を実装し、ユーザーが動作を確認済みです。** 当時のGo2配置先は `/home/unitree/go2-hold-4c0ee6a`、systemdで自動起動します。実機操作モードでも、起動・再接続だけでは移動しません。本体LiDARは後回しにしています。

- [外出前の起動・ノートPCからの遠隔復旧](docs/remote-recovery.md)
- [映像通信量削減・遅延の測定結果と限界](docs/video-optimization.md)
- [長押し操作の仕様](docs/hold-control.md)

## D1-550 アームの開発（revision 12）

実機に接続せずに制御と画面の変更を確認できます。リポジトリのルートで Python 3.12 を使い、次のテストを実行してください。

```powershell
python -B -m unittest tests.test_arm tests.test_d1_config tests.test_d1_inward tests.test_d1_jog tests.test_d1_local tests.test_d1_model tests.test_d1_observation tests.test_d1_program tests.test_d1_sequence tests.test_server
```

- [D1 開発ガイド](docs/d1-arm.md)にモデルの入手・照合、模擬ブラウザ試験、制御の流れをまとめています。メッシュを使う試験には別途モデルと依存ライブラリが必要です。
- Windows で練習モデルを開く入口は `Start-Go2-Arm-Practice.cmd` です。通常の `Start-Go2-Arm.cmd` は実機接続用です。[ローカル設定](docs/d1-local.md)は Git 管理外で準備してください。

## ノートPCからGo2とデスクトップを起動する

**WindowsのノートPCのPowerShell** で以下を実行します。両機は電源ON・ネット接続済み、ノートPCは共有を許可されたTailscaleへログインしておいてください。デスクトップは `agono` でWindowsにログインしたままにします（画面ロックは可、ログアウト・スリープは不可）。この操作は電源投入ではなく、プログラムの起動です。

初回のみ、GitHubのこの非公開リポジトリを読めるアカウントで認証し、取得します。GitとWindowsのOpenSSHクライアントが必要です。

```powershell
cd $HOME
git clone https://github.com/sakamotorui0321/go2-remote.git
cd go2-remote
```

2回目以降は、取得済みのコードを更新します（取得は **pull**、変更をGitHubへ送るのがpushです）。ノートPCで編集中の変更があってpullに失敗した場合は、その変更を消さず確認してください。

```powershell
cd "$HOME\go2-remote"
git pull --ff-only
```

初回はSSH接続も確認します。デスクトップ側の認証には **Windowsアカウントのパスワード（PINではありません）**、または登録済みSSH鍵を使います。ホスト鍵の初回確認では接続先と指紋を照合してください。鍵やパスワードをGitHubへ保存する必要はありません。

```powershell
ssh -p 2222 agono@100.74.225.72 whoami
ssh unitree@100.121.105.12 hostname
```

このPCのSSH受付は **2222番** です。TailscaleはWSL側、OpenSSHはWindows側なので、Tailscale Serveで `2222 → Windowsのlocalhost:22` を転送しています。22番への直接接続では起動できません。Windowsのパスワード認証または登録済み鍵が必要です。ED25519ホスト鍵の確認済み指紋：`SHA256:+7uk+zp33Tciai2ICvZnuqVqjVdNEabdCoZ0QJJ8vrE`。

**両方を起動：** Go2のsudoパスワードを求められたら端末内だけに入力します。起動済みならそのまま使い、移動指令は送りません。Go2は既存の起動時歩容設定を引き続き使います。

```powershell
cd "$HOME\go2-remote"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\start-remote.ps1
```

完了後、[操作サイトを開く](http://100.74.225.72:8091/)。起動コマンドが終わったらノートPCのターミナルは閉じて構いません。Go2はsystemd、このPCはタスクスケジューラ内の監視処理で動作します。サイト到達の確認と、映像・点群の更新確認は別です。

**状態確認のみ：**

```powershell
cd "$HOME\go2-remote"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\start-remote.ps1 -Action Status
```

**デスクトップだけ起動：** Go2がまだ起動していなくても使えます。

```powershell
ssh -p 2222 agono@100.74.225.72 'schtasks.exe /Run /TN Go2RemoteViewer'
```

Go2が起動直後の場合、内部LANの準備に3〜4分かかることがあります。Go2だけの再起動・復旧は [遠隔復旧手順](docs/remote-recovery.md) を参照してください。ノートPCの `git pull` はコード取得だけで、Go2やデスクトップの稼働コードを自動更新しません。

### デスクトップ側の初回設定（現在のPCでは登録済み）

このPCはSSHサーバーが稼働済みです。以下で現在のユーザーのWSL環境を使う `Go2RemoteViewer` タスクを登録しました。別PCへ移す場合は、そのPCへのSSH認証・Tailscale・WSL・Go2接続鍵・依存パッケージを準備し、そのPC上のPowerShellで一度実行します。

```powershell
cd 'C:\Users\agono\OneDrive\ドキュメント\ChatGPT\Go2_遠隔'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\install-desktop-task.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\install-desktop-ssh.ps1
```

`install-desktop-ssh.ps1` はこのPCのWSLミラーネットワーク用です。Windows SSHへの接続を確認してから、Tailscale内限定の2222番転送を永続設定します。Windowsファイアウォールを広げたり、インターネット公開したりしません。WSL/Tailscale自体が停止している場合、この経路では起動できません。

登録スクリプトはパスワードを保存せず、Windowsの電源設定・SSH公開範囲を変更しません。停止からの遠隔起動には、ノートPCからこのPCへのSSH認証が必要です。ログアウト後・Windows再起動後の無人ログインは設定していません。

2026-10-02確認：タスク登録、サイト起動済み時のタスク実行（終了0・二重起動なし）、サイト応答、SSH失敗・サイト未応答の模擬検証を完了。ノートPCからの実SSH認証、停止中からの遠隔起動、Windows再起動後の動作は未確認です。

同日追記：ノートPCからの22番接続拒否を受け、上記2222番転送を追加。Tailscale IPの2222番からWindows OpenSSHのバナーとホスト鍵をローカル検証済みです。ノートPCからの認証・タスク起動は再確認待ちです。

## 次の作業：研究室デスクトップへの移行

花検出・数値深度・地図生成をPC側へ移す候補も実装しました。[RGB-D移行候補と実機切替手順](docs/rgbd-migration.md)を参照してください。通常の閲覧モードと独立したプレビューで準備し、Go2のカメラ所有者切替は承認後に試験します。

**デスクトップ配信を実装・実機確認済み。** Go2側で画像を縮小・圧縮してTailscale/SSHでPCへ受信し、Web配信します。デスクトップモードのみPillowが必要です。[起動・検証・残る処理](docs/desktop-viewer.md)を参照してください。花検出・地図生成は引き続きGo2側。ノートPC向けTailscale入口も設定済みで、ユーザーからサイト表示・映像接続成功の報告を受けています。

目標は **Go2 → Tailscale → 研究室デスクトップ（重い処理・Web配信）→ Tailscale → ノートPCのブラウザ**。Go2はWi-Fi、デスクトップは別ネットワークの有線LANです。Tailscale経由のデスクトップ実接続は確認済み。処理移行は上記の第一段階までです。

接続確認、現在の配置先、役割分離、引き継ぎ用の依頼文は [デスクトップ引き継ぎ](docs/desktop-handoff.md) を参照してください。外部公開サーバーは当面使いません。

## 画面の使い方

- 右上の「構成図 ↗」から接続のしくみを別タブで開けます（`/architecture`）。Go2 → デスクトップ → ノートPCの映像・点群の流れと、逆方向の操作指令を切り替えて表示します。説明用の図で、実際の通信状態の監視や機体操作は行いません。

- 中央に選択した映像を1つ表示。右上の「本体／外付け」で切り替えます。パネルは折りたためます。
- 本体の正面カメラは8080番の `/stream`、RealSense RGBとDepthは8086番の `/color` と `/depth` を使います。RGBは既存の検出枠付き、Depthは疑似カラーです。
- 外付け欄のL2は `/unilidar/cloud` を3D点群として表示します。ドラッグで回転、ホイールで拡大。機器の取付位置は未確認で、センサー座標系の表示です。本体候補 `/utlidar/cloud_deskewed` は受信待ちと表示します。補助表示の3DはRealSense由来の描画映像です。
- 接続中にソースを切り替えると、前のリクエストを中止して選択先へ接続します。「映像を切断」で受信終了。既存の配信元サービスは停止しません。ROS点群の追加購読は要求が途絶えて3秒で解除します。1画面での利用を想定しています。
- 下部の移動・旋回・停止ボタンは無効です。コマンド欄は `help`、`status`、`view rgb` などの表示操作のみで、OSシェルではありません。
- ヘッダーはアプリAPIの往復時間と表示データ本文の受信量（直近約5秒）を表示。映像の受信FPS、最終受信時刻、点群のROS受信からの経過時間も表示します。通信量にはSSH等のヘッダーを含みません。電池は未取得です。
- 映像は5秒の取得タイムアウトで非表示にし、点群はROS受信から2秒を超えると消します。既存MJPEGには撮影時刻がなく、停止した撮影画像を配信し続ける場合の検知は未実装です。受信時刻は撮影時刻ではありません。

## 実機の受信モード

Go2の既存サービスが動いている状態で、リポジトリ内から起動します。ROS Foxy/CycloneDDSと既存OpenCVを利用し、追加パッケージのインストールは不要です。

```bash
bash deploy/run-sensors.sh
```

`--sensors` モードではブラウザの全データが8090番を通ります。8080/8086番はGo2内部のループバックで読みます。`stream_origin` / `front_origin` はこのモードでは使いません。SSH転送は8090番だけで足ります。

```powershell
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 127.0.0.1:8090:127.0.0.1:8090 unitree@<GO2_IP>
```

| 転送品質 | 最大取得頻度 | 映像 | 点群上限 |
|---|---:|---|---:|
| 省通信 | 2 fps | 最大幅480px・JPEG品質50 | 1,000点 |
| 標準 | 4 fps | 最大幅800px・JPEG品質70 | 2,500点 |
| 高品質 | 6 fps | 元JPEG | 6,000点 |

点群のROS側取り込みは最大約5Hzです。6fps設定でも毎回異なる点群になる保証はありません。映像は既存MJPEGから1枚取得して必要なら縮小する方式で、画像取得ごとにローカル配信へ接続します。回線状況と処理時間により実際の頻度は下がります。低遅延走行用の映像方式は未検証です。

## ROSなしの画面起動

```bash
python -m go2_remote
```

ブラウザで `http://127.0.0.1:8090` を開きます。「映像に接続」で既存配信へ接続します。Go2が停止中でも画面とAPIは起動しますが、実映像は表示できません。模擬映像を実データとして表示することはありません。

```bash
python -m unittest discover -s tests -v
```

ローカル設定を使う場合は `config.example.json` を `config.local.json` にコピーし、次のように起動します。

```bash
python -m go2_remote --config config.local.json
```

`stream_origin` と `front_origin` は **ブラウザから見た** 配信先です。既定はそれぞれ `http://127.0.0.1:8086` と `http://127.0.0.1:8080`。ROSなしモードではアプリは映像の中継・圧縮をしません。旧設定に `front_origin` がなくても既定値で動作します。

## 構成とワークフロー

```mermaid
flowchart LR
  F[前面カメラ] --> R[既存ROSトピック]
  R --> J[既存 go2-mjpeg / 8080]
  J -->|MJPEG・SSH転送| B
  O[自己位置 sportmodestate] --> R
  D[RealSense カラー・深度] --> M[既存 go2-map / 8086]
  R --> M
  M -->|MJPEG・SSH転送| B[ノートPCのブラウザ]
  A[新規 go2-remote / 8090] -->|画面・API・SSH転送| B
  L[L2 LiDAR /unilidar/cloud] -->|選択時に購読・間引き| A
  M -->|センサーモードではJPEG取得・縮小| A
  J -->|センサーモードではJPEG取得・縮小| A
```

```mermaid
flowchart TD
  P[PCで編集] --> T[テスト・差分確認]
  T --> G[GitHubのprivateリポジトリへ保存]
  G --> C[Go2へ新規ディレクトリとして配置]
  C --> H[手動起動・SSH転送で閲覧確認]
  H --> V[データ鮮度・通信断・負荷確認]
  V --> S[必要なら専用systemdサービス化]
  S --> N[LiDAR表示・遠隔接続・操作を段階追加]
```

| ファイル | 役割 |
|---|---|
| `go2_remote/server.py` | 閲覧画面・設定・アプリ状態API |
| `go2_remote/web/` | 日本語の閲覧UI |
| `config.example.json` | 秘密情報を含まない設定例 |
| `deploy/go2-remote.service.example` | 明日以降に検討する専用サービス例 |
| `tests/test_server.py` | 操作拒否、設定制約、ルート制限、状態表示の検証 |
| `.github/workflows/check.yml` | Python 3.8/3.12のCI定義 |
| `docs/progress-2026-09-30.md` | 確認済み事実と翌日の引き継ぎ |

先生の既存コードはローカルの `go2-reference-*` に保管しています。これはGit管理対象外です。新規コードのみをこのリポジトリで管理し、既存サービスを置き換えず併存させます。パスワード・SSH鍵・認証トークン・映像・実験ログはコミットしません。

## 機体の起動確認

再起動後はIPやセンサー状態を再確認します。10月1日はL2用IPを確認し、配信サービス再起動後に `odom=OK` へ復帰しました。単にサービスがactiveでも受信を保証しません。

1. 充電・電源投入後、Go2側で `ip -br addr` を確認。同じ研究用Wi-FiからSSHへ接続する。
2. `systemctl --no-pager --full status go2-l2 go2-camera go2-mjpeg go2-map` とログを確認する。必要な内部IPは `eth0` の `192.168.123.18/24` と `192.168.1.2/24`。ネットワークを変更する前に既存設定・スクリプトを読む。
3. 既存の診断でカメラ、LiDAR、自己位置の受信を確認。`active` だけでデータ正常と判断しない。
4. このリポジトリをGo2の **新規** `/home/unitree/go2-remote` に配置する。GitHub認証をGo2に置く必要がなければ、PCからアーカイブを転送する（下記）。既存ディレクトリがあれば上書きせず内容を確認する。
5. Go2でテスト後、手動起動する。既存の8080/8086番に加えて、8090番のループバックだけを使用する。
6. ノートPCでSSH転送を開き、閲覧する。前面カメラ・深度・自己位置の更新を個別に確認する。実機での初回確認結果を進捗記録へ追記する。
7. 手動検証が通った後にのみ専用サービス化を検討する。外部からの接続方法と操作機能は別途実装・検証する。

### 初回配置例

PCのリポジトリで、`<GO2_IP>` を当日の確認値に置き換えます。Git管理されたファイルだけを転送します。

```powershell
git archive --format=tar -o "$env:TEMP\go2-remote.tar" HEAD
scp "$env:TEMP\go2-remote.tar" unitree@<GO2_IP>:/home/unitree/go2-remote-upload.tar
ssh unitree@<GO2_IP>
```

Go2側で、新規ディレクトリの作成に成功した場合だけ展開します。

```bash
mkdir /home/unitree/go2-remote && tar -xf /home/unitree/go2-remote-upload.tar -C /home/unitree/go2-remote
cd /home/unitree/go2-remote
python3 -m unittest discover -s tests -v
cp -n config.example.json config.local.json
python3 -m go2_remote --config config.local.json
```

別のWindows PowerShellで転送を開きます（ローカル8090/8080/8086番は空けておく）。以前のトンネルはCtrl+Cで閉じてから実行してください。

```powershell
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 127.0.0.1:8090:127.0.0.1:8090 -L 127.0.0.1:8080:127.0.0.1:8080 -L 127.0.0.1:8086:127.0.0.1:8086 unitree@<GO2_IP>
```

Chromeで `http://127.0.0.1:8090` を開きます。アプリとトンネルはそれぞれの端末でCtrl+Cで終了します。既存のGo2配信サービスは停止しません。

### 配置済みの初版から新UIへ更新

PC側で上記の `git archive` と `scp` を行った後、Go2側で新しいディレクトリへ展開します。旧版と設定を残すため上書きしません。

```bash
if mkdir ~/go2-remote-ui-20261001; then
  tar -xf ~/go2-remote-upload.tar -C ~/go2-remote-ui-20261001 &&
  cd ~/go2-remote-ui-20261001 &&
  python3 -m unittest discover -s tests -v
fi
```

テスト成功後、旧 `python3 -m go2_remote` を動かしている端末でCtrl+C。その後、新しいディレクトリで起動します。旧版で独自設定を使っていた場合は `config.local.json` をコピーし、`--config config.local.json` を付けて起動してください。

```bash
cd ~/go2-remote-ui-20261001
python3 -m go2_remote
```

8080番も含む上記SSH転送を開き直し、ChromeでCtrl+Shift+Rを押します。戻す場合は新UIのプロセスをCtrl+Cで停止し、`cd ~/go2-remote` から以前の起動コマンドを実行します。ネットワーク設定や既存サービスの変更は不要です。

### サービス化と戻し方

`deploy/go2-remote.service.example` は未インストールの見本です。手動検証後、パス・ユーザーを確認して `/etc/systemd/system/go2-remote.service` に配置し、`daemon-reload` と `enable --now` を行う想定です。初回は自動化せず、ログを確認してください。停止する場合は `sudo systemctl disable --now go2-remote`。新規サービスだけを止めれば、元の8086番配信に戻れます。`go2-map` など既存サービスをこの作業で変更する必要はありません。

## 実装上の境界

- `/api/status` はアプリの応答確認だけです。センサー鮮度は常に未検証と表示します。
- 操作未指定の起動ではPOSTを拒否。`--control live`は速度指令を送れるため、実機承認済みの配備にだけ使用します。
- 補助表示の3DはRealSense深度由来です。L2は別のXYZ点群表示です。取付補正後、機体の推定odom座標へ変換して5〜120秒保持できます。[L2保持表示の設定と制限](docs/l2-map.md)を参照してください。
- HTTPサーバーは試作用で、ループバック限定です。インターネット向け公開サーバーではありません。
- 出張先からのSSHには、大学側への到達経路（管理者が許可したVPN等）が別途必要です。SSH転送だけでは外部から学内LANへ到達できません。先生の既存Tailscale登録を変更しません。
- 操作実装前に、データ最終受信時刻・タイムアウト・押している間だけ移動・速度上限・操作権限・古い指示の破棄・再接続時の自動再開禁止・Go2側の通信断停止・現地停止手段を検証します。

## 次の開発項目

- [x] 初版をGo2で手動配置・起動・閲覧確認
- [x] 本体／外付け切替とボタン／コマンド欄のUI
- [x] 新UIをGo2へ更新し、各表示を確認
- [x] 映像受信時刻・FPS・受信量と点群の受信経過時間を表示
- [ ] 配信元の撮影時刻、自己位置の鮮度を取得
- [x] `/unilidar/cloud` の購読・間引き・ブラウザ表示
- [ ] `/utlidar/cloud` が受信できない理由と内蔵/外付けセンサー対応を確認
- [x] 画質・FPS・点数の転送プリセットを追加し実機でJPEGサイズを比較
- [ ] 学外回線で遅延・負荷の長時間測定、動画圧縮方式の検討
- [ ] 認証と遠隔接続経路を決定
- [ ] 操作機能を独立モジュールで実装し、模擬テスト後に現地で検証

実験記録を収集する際は、ユーザー指定の実験データ保存先のREADME・INDEXと保存ルールを先に確認します。既存ログは上書きしません。

## 現在の配置と再起動

現在はsystemdへ登録済みで、通常は以下の旧手動起動は不要です。[遠隔起動・復旧](docs/remote-recovery.md)を使ってください。以下は旧センサー版へ戻す場合の参考です。

```bash
cd ~/go2-remote-sensors-20261001
bash deploy/run-sensors.sh
```

稼働中のプロセスIDは配置先の `viewer.pid`、ログは `viewer.log` にあります。停止前にPIDの実行コマンドと作業ディレクトリを確認してください。旧版は `~/go2-remote` と `~/go2-remote-ui-9c30b5f` に残しています。新アプリを終了して旧ディレクトリで `python3 -m go2_remote` を起動すれば戻せます。旧版を使う場合は8080/8086番のSSH転送も必要です。

## 別PCから使う

Windows用の初期設定・自動再接続・記録ダウンロードは [配布用クライアント](delivery/Go2-Remote-PC/) にあります。[ブラウザ用手順書](delivery/Go2-Remote-PC/Guide.html)／[Word手順書](delivery/Go2-Remote-PC/Guide.docx) を参照してください。秘密鍵・パスワードは含めません。別PCのTailscaleアクセス許可とSSH鍵登録が必要です。

Macでも、SSH接続ができれば次のトンネル経由で同じ画面を使えます。Windowsのcmd／PowerShell起動ファイルはMac用ではありません。

```bash
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=10 -o ServerAliveCountMax=3 -L 127.0.0.1:8090:127.0.0.1:8090 unitree@100.121.105.12
```

実行したまま `http://127.0.0.1:8090/` を開きます。Mac側にPythonやROS、Webサーバーは不要です。この単独コマンドは自動再接続しないため、切断時は実行し直します。

## 記録と検証

[動画録画](docs/direct-recording.md)／[ROS 2 bagの記録と再生](docs/rosbag.md)。PCのSSHが切れてもGO2本体で記録が続きます。GO2の再起動・サービス更新では停止するため、バッテリー交換前に記録を停止してください。bag再生はdomain 77・localhost限定で、ライブ操作やライブ画面とは独立しています。

2026-10-16の配置先は `/home/unitree/go2-direct-20261016-120835-6e385d07`。稼働中の配置先は `systemctl show go2-remote.service -p WorkingDirectory --value` で確認できます。全対象bagの再生で発生した異常終了への対応として、再生側はFast DDSを使っています。保存データは読み出し確認済みですが、再生受信側には一部取りこぼしがあり、全件一致を保証していません。

## 次の測定を公開ビューアーへ追加する

公開結果と変換ツールは [measurement-results](https://github.com/sakamotorui0321/measurement-results) に統合しました。Go2とStarling2を同じサイトで管理します。

1. Go2直接接続画面で「録画開始」と「bag記録開始」を押します。5つの映像・点群ソースと8つのセンサー系ROSトピックが初期選択されます。各ソースの件数を確認し、終了時に両方を停止します。
2. 確定した録画と同時収録のbagを、PCの実験フォルダの `raw/録画ID/` と `raw/rosbags/bag-ID/` にコピーします。録画・bagは独立したIDのため、組み合わせを実験記録に残してください。
3. `measurement-results` のルートで次を実行します。一覧も更新されます。

```sh
python3 scripts/import_measurement.py go2 "/path/to/実験/raw/録画ID" 2026-11-05_103000_畝A --title "畝A・午前の走行" --bag "/path/to/実験/raw/rosbags/bag-ID"
```

生成先は `measurement-results/go2/measurements/測定ID/` です。ローカル表示を確認後、統合リポジトリへ反映してください。変換条件やStarling2の追加手順も統合先READMEに記載しています。

### 登録経路を走行する

「経路走行」で登録経路を選び、「操作を有効にする」→「経路をスタート」を押します。手動操作だけが長押し式です。経路はブラウザからの通信が続く間、自己位置に基づいて進みます。自己位置が一時的に欠けたら停止し、同じ座標系で位置が復帰すると残りの区間を再開します。位置の飛び、通信断、画面を離れる操作、停止ボタンでは経路を終了します。障害物回避は行いません。

経路一覧はGo2側の [route.py](go2_remote/route.py) の `ROUTES` に登録します。ID、表示名、経路説明、走行処理を追加して配備すると、操作画面の選択肢に反映されます。初期登録は「3.5 m 往復」（帰着時は逆向き）と「1 m 直進」です。
