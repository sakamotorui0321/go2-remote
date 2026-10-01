# 花検出・数値深度・地図処理の移行候補

2026-10-01実装。既存の閲覧経路を保ったまま、別ポートで準備する。実機のカメラ所有者切替は承認とsudo操作が必要。コード作成・モデル読込・模擬HTTP試験だけを、実機移行完了と扱わない。

## 役割

| Go2 / Foxy | デスクトップ / ROS不要 |
|---|---|
| 既存のRealSense取得とcolorへのdepth alignment | 読取専用HTTPでフレーム受信 |
| 描画前BGR8、Z16数値深度の可逆圧縮 | 花検出、bbox中央の深度推定 |
| RealSense SDKによる校正ray生成（初回のみ） | 校正ray×深度[m]による逆投影 |
| 撮影時刻・時刻ドメイン・連番、受信経過時間 | XYZ変換・5cmボクセル地図、最大10万点 |
| 鮮度付き自己位置（位置XYZとyaw） | RGB/Depth/俯瞰/3D画像の生成・Web配信 |

Go2にある`rs_map_mjpeg.py`を参照し、カメラの二重取得を避けるためその**別コピー**へエクスポートを挿入する。元ファイルのSHA-256が確認時と異なれば生成を中止する。`GO2_REMOTE_OFFLOAD=1`の候補コピーではYOLOの読込・検出・点群蓄積・map/3d/all合成を省き、既存RGB/DepthのMJPEGは残す。

元プログラムやモデル重みは`go2-reference-*`、`models/`に保管しGit対象外。原本をGitHubへアップロードしない。

## 構成と時刻

- Go2 exporter: `127.0.0.1:8093`、`GET /api/rgbd`と`GET /api/calibration`のみ。POSTは403。
- 数値形式は`G2D1`ヘッダー＋JSON＋zlib。uint8 BGR、little-endian uint16 depth、float32校正ray。pickleは使わず、圧縮前後のサイズ・shape・dtypeを検証。
- RGB-Dは要求中だけ最大2Hz。最新1フレームだけ保持。校正rayはRealSenseの歪みモデルをSDKで計算し、PCはRealSense SDKに依存しない。
- 撮影時刻はデバイス時計の値とドメインをそのまま保持。UTCやPC時計と一致したとは扱わない。
- 2秒の鮮度予算へ上流経過時間・通信・PC処理時間を含める。同じsession/sequenceで地図を重複更新しない。通信断、待機、自己位置喪失/復帰、取得プロセス再起動では地図をリセット。
- 自己位置は最新受信値との近似対応。yawのみでroll/pitchは未使用。地図座標は`body`または`world-yaw`。世界座標へはXYZ全部を加算するため、従来コードのZ固定とは異なる。実座標・取付値との照合は必要。
- 花の位置は現在フレームの検出であり、永続的な花の同一性追跡は未実装。地図の表示中心も現在点群から決める簡易表示。

## PC環境

今回の専用環境は`/home/sakamotorui/.venvs/go2-processor`。`PYTHONNOUSERSITE=1`により既存ユーザー環境のNumPy2/OpenCV不整合を避ける。グローバルなNumPyやROSを変更しない。

CPU用torch/torchvisionを公式CPU indexから導入し、Go2と同じUltralytics 8.4.86でモデルを読み込む。既存のUbuntu NumPy1.26.4/OpenCV4.6.0を利用した検証は成功。完全に独立した環境を作る場合は`requirements-processor.txt`を使う。GPU対応PyTorchは未導入、CUDA推論速度は未測定。

```bash
python3 -m venv --system-site-packages ~/.venvs/go2-processor
PYTHONNOUSERSITE=1 ~/.venvs/go2-processor/bin/python -m pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
# 依存ライブラリを満たす環境でGo2と同じ版を導入。自動インストールは実行時に禁止。
PYTHONNOUSERSITE=1 ~/.venvs/go2-processor/bin/python -m pip install --no-deps ultralytics==8.4.86
```

モデルは`models/tomato_flower_yolov8n.pt`にコピーして原本とのSHA-256を照合する。デフォルトモデルの自動ダウンロードやAI API課金はない。推論APIは[Ultralytics公式](https://docs.ultralytics.com/modes/predict/)を参照。

## 候補の準備とPCプレビュー

```bash
python3 tools/prepare_rgbd_source.py go2-reference-20261001/rs_map_mjpeg.py go2-reference-20261001/rs_map_rgbd_v2.py
GO2_PROCESSOR_PYTHON=$HOME/.venvs/go2-processor/bin/python \
  bash deploy/run-processor.sh unitree@<GO2_IP> ~/.ssh/<専用鍵> models/tomato_flower_yolov8n.pt
```

プレビューは`http://127.0.0.1:8094`。Go2既存8090→ローカル19090のSSHは既存デスクトップ版のものを使うので、そのトンネルを終了しない。新しいraw用転送19093→Go2:8093だけを追加する。前面/L2は既存経路、RGB/Depth/map/3dはPC処理へ切り替わる。旧6画面は選択不可。

## 承認後の実機試験と復旧

新しいGo2専用ディレクトリへコードと生成した候補コピーを転送し、構文確認を行う。既存`launch_rs_map.sh`は`pkill`を含むため起動しない。

```bash
# Go2の端末でユーザー承認後に実行。sudo認証は本人が入力。
sudo bash /home/unitree/<新規配置>/deploy/try-rgbd-source.sh \
  /home/unitree/<新規配置>/rs_map_rgbd.py
```

このスクリプトは既存go2-mapがactiveの場合だけ停止し、unitreeユーザーとして候補を起動する。既定180秒（指定時30〜600秒）で候補を終了し、元のgo2-mapをstartする。中断・候補の異常終了時も復旧を試みる。前面カメラ・L2・既存SSH・機体操作には触れない。OS停止や強制終了等で復旧できなければ、候補プロセス終了を確認後`sudo systemctl start go2-map`で戻す。activeだけで復旧成功とせず、新しいRGB/Depth受信を確認する。

試験中は旧map/3d/allが停止し、既存RGBは花枠なしになる。初回校正計算やモデルのウォームアップで待機が出る可能性がある。候補のrawパケットとPC処理結果を確認し、原本保持・設定・時計差・結果を指定実験データへ記録する。

**常用切替・自動起動は別作業。** 試験スクリプトは終了時に必ず元へ戻す。成功後にCPU/GPU負荷・検出品質・座標・長時間通信を評価してから、正式なサービス置換を決める。

## 2026-10-01の実機試験

承認済み180秒試験を実施し、元のgo2-mapへ復帰した。実機試験版はbb0b77d。
PC記録の19:27:21〜19:30:14 JSTに146回の観測があり、全観測でRGB・Depth・map・3dの4出力がHTTP 200、processor.fresh=trueだった。
転送・推論・描画を含むprocessing_secondsは平均0.368秒、範囲0.264〜0.536秒（観測時の最新処理値であり全フレームの統計ではない）。
地図点数は最大7,895点、花検出は0件。花の精度、座標精度、CPU削減量、GPU、長時間安定性は未評価。

終了後、旧サービスactive・元Pythonプロセス・8093閉鎖を確認。旧経路8091でRGBとDepthの複数画像が変化したことも確認した。
ただし旧経路の復帰確認中に断続的なHTTP 502があり、無欠損の連続配信までは確認できていない。
試験終了後の候補8094のRGB-D取得失敗は、8093の試験用送信が終了したために起こる。

旧ソースの固定ログにより、推論を無効化した試験版でも「loading YOLO」「model loaded」「4画面合成」と表示された。
生成ツールのログを実際の動作に合わせて修正した。これは表示の修正であり、修正版を使った実機再試験・常用切替は未実施。
生ログ・画像・解析は実験データのgo2-remote/2026-10-01_191622_RGBD処理移行試験に保存し、Gitには含めない。
