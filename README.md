# Go2 Remote

Go2搭載PCに配置する遠隔閲覧アプリのひな形です。既存の `rs_map_mjpeg.py` が配信する映像をブラウザに表示します。Python 3.8以降の標準ライブラリだけで起動できます。

**2026年9月30日現在：ローカルで検証する閲覧専用のひな形。Go2への配置と実機での動作確認は未実施です。** 操作指令を送信するコードはありません。LiDAR表示・認証付き外部接続・操作機能は今後追加します。

## 起動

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

`stream_origin` は **ブラウザから見た** 既存配信の接続先です。アプリはストリームの中継・圧縮をしません。既定は `http://127.0.0.1:8086`。SSH転送利用時はそのまま使えます。同一LANでPC上から試す場合のみ、実機の現在IPを使う設定が可能です。

## 構成とワークフロー

```mermaid
flowchart LR
  F[前面カメラ] --> R[既存ROSトピック]
  O[自己位置 sportmodestate] --> R
  D[RealSense カラー・深度] --> M[既存 go2-map / 8086]
  R --> M
  M -->|MJPEG・SSH転送| B[ノートPCのブラウザ]
  A[新規 go2-remote / 8090] -->|画面・API・SSH転送| B
  L[L2 LiDAR /unilidar/cloud] -. 今後追加 .-> A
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

## 明日 2026年10月1日の手順

今日はユーザーがバッテリー切れに伴う電源停止を予定しています。停止完了は未確認です。今日のIPやセンサー状態が明日も同じとは限りません。

1. 充電・電源投入後、Go2側で `ip -br addr` を確認。同じ研究用Wi-FiからSSHへ接続する。
2. `systemctl --no-pager --full status go2-l2 go2-camera go2-mjpeg go2-map` とログを確認する。必要な内部IPは `eth0` の `192.168.123.18/24` と `192.168.1.2/24`。ネットワークを変更する前に既存設定・スクリプトを読む。
3. 既存の診断でカメラ、LiDAR、自己位置の受信を確認。`active` だけでデータ正常と判断しない。
4. このリポジトリをGo2の **新規** `/home/unitree/go2-remote` に配置する。GitHub認証をGo2に置く必要がなければ、PCからアーカイブを転送する（下記）。既存ディレクトリがあれば上書きせず内容を確認する。
5. Go2でテスト後、手動起動する。既存の8080/8086番に加えて、8090番のループバックだけを使用する。
6. ノートPCでSSH転送を開き、閲覧する。前面カメラ・深度・自己位置の更新を個別に確認する。実機での初回確認結果を進捗記録へ追記する。
7. 手動検証が通った後にのみ専用サービス化を検討する。外部からの接続方法と操作機能は別途実装・検証する。

### 配置例（明日実行）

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

別のWindows PowerShellで転送を開きます（ローカル8090/8086番は空けておく）。

```powershell
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 -L 127.0.0.1:8090:127.0.0.1:8090 -L 127.0.0.1:8086:127.0.0.1:8086 unitree@<GO2_IP>
```

Chromeで `http://127.0.0.1:8090` を開きます。アプリとトンネルはそれぞれの端末でCtrl+Cで終了します。既存のGo2配信サービスは停止しません。

### サービス化と戻し方

`deploy/go2-remote.service.example` は未インストールの見本です。手動検証後、パス・ユーザーを確認して `/etc/systemd/system/go2-remote.service` に配置し、`daemon-reload` と `enable --now` を行う想定です。初回は自動化せず、ログを確認してください。停止する場合は `sudo systemctl disable --now go2-remote`。新規サービスだけを止めれば、元の8086番配信に戻れます。`go2-map` など既存サービスをこの作業で変更する必要はありません。

## 実装上の境界

- `/api/status` はアプリの応答確認だけです。センサー鮮度は常に未検証と表示します。
- `/api/control` を含むPOSTは403で拒否。ROSやUnitree SDKの操作処理はありません。
- 今の3DはRealSense深度から生成された画像で、ブラウザで操作できる生の3D点群ではありません。LiDAR点群も含みません。
- HTTPサーバーは試作用で、ループバック限定です。インターネット向け公開サーバーではありません。
- 出張先からのSSHには、大学側への到達経路（管理者が許可したVPN等）が別途必要です。SSH転送だけでは外部から学内LANへ到達できません。先生の既存Tailscale登録を変更しません。
- 操作実装前に、データ最終受信時刻・タイムアウト・押している間だけ移動・速度上限・操作権限・古い指示の破棄・再接続時の自動再開禁止・Go2側の通信断停止・現地停止手段を検証します。

## 次の開発項目

- [ ] Go2で手動配置・起動・閲覧を確認
- [ ] 映像・自己位置・点群の最終受信時刻と鮮度を表示
- [ ] `/unilidar/cloud` の購読・間引き・ブラウザ表示
- [ ] `/utlidar/cloud` が受信できない理由と内蔵/外付けセンサー対応を確認
- [ ] CPU・メモリ・通信量・遅延を測定し、映像圧縮方式を検討
- [ ] 認証と遠隔接続経路を決定
- [ ] 操作機能を独立モジュールで実装し、模擬テスト後に現地で検証

実験記録を収集する際は、ユーザー指定の実験データ保存先のREADME・INDEXと保存ルールを先に確認します。既存ログは上書きしません。
