# 出張先からの直接接続とGO2本体への録画

2026-10-15追加。構成は **ノートPC → Tailscale/SSH → GO2搭載PC**。デスクトップPCの起動は不要です。GO2とノートPCのTailscale接続・SSH認証は必要です。GO2のインターネット接続は出張先でも別途必要です。既存のGO2側カメラ・YOLO・LiDARサービスを使います。

## GO2の電源を入れた後の更新

このリポジトリのフォルダーでPowerShellを開き、停止状態の機体で実行します。2026-10-16に実機へ反映済みです。以降の更新も同じ手順で行います。更新時には閲覧サービスが再起動し、進行中の録画は終了します。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\update-go2.ps1
```

既定の接続先は `unitree@100.121.105.12`。変更時は `-Target unitree@接続先`、SSH鍵の指定は `-IdentityFile 鍵ファイルのパス` を追加します。認証情報をコードに書く必要はありません。

手元の変更も含めて `go2_remote` と `deploy` を固め、GO2の `/home/unitree/go2-direct-日時-ID/` へ展開します。既存のsystemdサービスのExecStartだけをドロップイン設定で更新し、既存の操作モード設定 `/etc/go2-remote/control.env` とネットワーク・歩容設定を引き継ぎます。sudoパスワードはSSH端末内で入力します。GO2側に既存のサービスとcontrol.envが必要です。

APIの確認に失敗した場合は前の設定に戻します。センサーの鮮度・走行・実際の記録内容はAPIの応答だけでは保証できません。初回更新後は現地で確認してください。旧配置先と過去の録画は削除しません。録画先はリリース外の `/home/unitree/go2-recordings/` です。

オフラインで更新パッケージだけ作る場合：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\update-go2.ps1 -PrepareOnly
```

## 直接接続

`Start-Go2-Direct.cmd` をダブルクリックするか、以下を実行します。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\deploy\start-direct.ps1
```

SSH接続後にブラウザで <http://127.0.0.1:8090/> を開きます。ターミナルは開いたままにします。Ctrl+Cで接続終了。ポート使用中なら `-LocalPort 8092` を指定し、ブラウザも8092番で開きます。GO2のサービスが停止している場合は、既存の `deploy/manage-go2.ps1 -Action Start` で起動できます。

画面の長押し操作と通信断時の停止・再有効化ルールは従来通りです。SSH接続自体は操作権限を有効にしません。デスクトップ経由の8091番画面では新しい録画APIは利用できないため、上記の直接接続画面を使ってください。

## 録画と再録画

Web画面の「GO2本体に録画」で保存対象を選び「録画開始」。本体カメラ・RealSense RGB（既存YOLOの描画込み）・疑似カラーDepth・着色用RGB＋数値深度・外付けLiDAR・本体LiDARが初期選択です。受信件数は対象ごとに確認してください。

- 「録画停止」で保存を終了します。
- 「新しい録画を開始（再録画）」で現在の保存を終了し、現在選択されている対象を別の日時フォルダーで保存します。
- ブラウザを閉じても、Wi-Fi/SSHが切れても、GO2側の録画は継続します。再接続して録画状態を確認できます。
- 電源断・サービス再起動では停止します。自動再開はしません。突然の電源断では最終フレームやログが不完全になる場合があり、manifestの最終状態がrecordingのまま残ることがあります。
- センサー欠損は対象ごとに表示します。0件の対象は収録できていません。空き容量1GiB未満または保存失敗時は録画を停止し、古いファイルを自動削除しません。

保存例：

```text
/home/unitree/go2-recordings/20261015T120000_123456Z_ab12cd34/
  manifest.json
  front_20261015T120000_123456Z_ab12cd34.mjpeg
  rgb_20261015T120000_123456Z_ab12cd34.mjpeg
  depth_20261015T120000_123456Z_ab12cd34.mjpeg
  front.jsonl
  rgb.jsonl
  depth.jsonl
  external-lidar.jsonl
```

名前の日時はUTC（末尾Z）。日本時間21時ならUTC12時です。マイクロ秒とランダムIDにより同じ秒の再録画も区別します。manifestに件数・対象・終了状態・エラーを記録します。

映像は最大4fpsのMJPEG動画（元JPEG品質）です。各JSONLに保存時刻・ファイル内オフセット・バイト長・取得時の鮮度メタデータを記録します。負荷や欠損によって実レートは下がります。MJPEGそのものは時刻を保持しないため、時間解析にはJSONLを併用してください。既存配信には撮影時刻がなく、取得・保存時刻は撮影時刻ではありません。

LiDARは既存の閲覧ブリッジが出すXYZ点群を最大4Hz・各6,000点で保存し、同じシーケンスの重複は省きます。点群の座標系、ROS受信時刻、利用可能な姿勢情報も保存します。未加工PointCloud2・強度・全点・rosbag形式ではありません。Depthは疑似カラー映像で、数値深度ではありません。YOLOの枠は配信映像にある場合に保存され、検出座標・クラス・信頼度の構造化出力は含みません。

録画停止後、必要なフォルダーをノートPCへコピーできます（保存容量に注意）。

```powershell
scp -r unitree@100.121.105.12:/home/unitree/go2-recordings/対象フォルダー .
```

FFmpegがあるPCではMJPEGをMP4へ変換できます。下記は固定4fps再生であり、欠損時の実時間を再現するものではありません。

```powershell
ffmpeg -f mjpeg -framerate 4 -i rgb_日時_ID.mjpeg -c:v libx264 -pix_fmt yuv420p rgb_日時_ID.mp4
```

## 初回の現地確認

1. 更新後、直接接続の画面で本体映像・RealSense・外付けLiDARが新しく更新されることを確認。
2. 10秒録画して停止し、選択した対象の保存件数・エラー・保存ファイルを確認。
3. 再録画し、別の日時名になり、旧ファイルが残ることを確認。
4. 録画中にブラウザを閉じ、再接続後に件数が増えていることを確認。
5. 安全な場所で長押し操作とボタンを離した後の停止を確認。

実機の負荷・映像遅延・保存レート・出張先の回線品質は未検証です。録画は既存カメラ配信を追加購読するため、GO2上のCPU・ストレージ・配信側の同時接続負荷を現地で確認してください。

## ROS 2 bag

ROSメッセージの記録・内容確認・隔離再生も追加しました。使い方と記録対象は [ROS 2 bagによる記録と検証](rosbag.md) を参照してください。

### L2着色に使う既定の録画項目

新版の録画UIとAPIでは着色用RGB-Dも初期選択されます。カメラ所有プロセスに対応するexporter（127.0.0.1:8093）が必要です。録画件数とソースエラーを確認してください。旧カメラサービス単独ではこの項目は取得できません。通常の検出付き配信を維持するカメラ所有者では準備済みスクリプトをGO2_REMOTE_OFFLOAD=0で起動します。既存サービスの停止・置換は別作業です。

rgbd.jsonlにフレーム番号・色と深度の各デバイス時計・Go2受信時刻・セッションID、各NPZに検出前BGR8とRGB画素に整列したZ16を保存します。intrinsics-<session>.jsonと.npyは深度スケール、内部校正、画素ray、カメラ間外部校正を保持します。同時選択したexternal-lidar.jsonlには保存スキャンの全有限XYZ、座標系、ROSヘッダ時刻、受信時刻、取得できた機体姿勢を保存します。カメラに対するL2の外部校正は別に測定します。

通常配信用の準備済みファイルは、配備用アーカイブを展開したディレクトリで次のように生成できます。元のカメラスクリプトのSHA-256を検査し、新しいファイルに書き出します。

```sh
python3 tools/prepare_rgbd_source.py /home/unitree/rs_map_mjpeg.py "$PWD/rs_map_rgbd.py"
```

常用するときのgo2-mapサービスは、従来のUserとWorkingDirectoryを維持し、環境変数 `GO2_REMOTE_OFFLOAD=0`、起動コマンド `/bin/bash <リリースの絶対パス>/deploy/run-rgbd-source.sh <リリースの絶対パス>/rs_map_rgbd.py` を使用します。このモードはカメラを一度開き、既存の推論・配信と同じプロセスでRGB-Dを取り出します。サービスの変更はカメラの所有者を切り替えられるときに行ってください。
