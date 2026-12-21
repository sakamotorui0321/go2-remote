# D1-550 アームの開発ガイド

対象は `20261217-v4` の revision 12 です。まず単体テストと模擬ブラウザを使うと、Go2・Jetson・D1 に接続せずに変更を確認できます。練習モデルを含め、オフライン開発に実機の接続設定や鍵は不要です。

## オフラインで確認する

コマンドはリポジトリのルートで実行します。Python 3.12 の独立した環境を使います。実験ログや実機から取得した設定は必要ありません。

### 制御と HTTP API

```powershell
python -B -m unittest tests.test_arm tests.test_d1_config tests.test_d1_inward tests.test_d1_jog tests.test_d1_local tests.test_d1_model tests.test_d1_observation tests.test_d1_program tests.test_d1_sequence tests.test_server
```

この組み合わせで角度変換、範囲内への復帰、保持と追従、区間の切り替え、観測専用モード、ブリッジの組み立て、共通 HTTP サーバーを確認します。ROS 2 や RViz2 は不要です。結果に `skipped` がある場合は `unittest` の直後に `-v` を追加し、未実施の項目と理由を確認してください。

### モデルの準備と照合

自己干渉と座標変換の試験、および RViz2 での練習には [Unitree 配布のモデル ZIP](https://oss-global-cdn.unitree.com/static/90b2525be5d84531ab9814f48b2f86a7.zip) を使います。ZIP はリポジトリに含めていません。

1. 配布ファイルを展開せずに `artifacts/d1-check-20261216/d1_model.zip` として保存します。パッケージは `d1_description` 1.0.0 で、URDF は `d1_description/urdf/d1_description.urdf` です。
2. 下記の PowerShell でファイル全体の SHA-256 を照合します。`go2_remote/arm_rviz.py` も読み込み時に同じ値を確認します。
3. メッシュ試験用の Python 環境に `numpy`、`scipy`、`python-fcl`（import 名は `fcl`）を用意し、上記のテストを再実行します。先にモデルを配置してください。

```powershell
$archive = 'artifacts/d1-check-20261216/d1_model.zip'
$expected = '76cbe7725b1640cf214a6aa97e27d995c33ad5e4a4e7f29d57ec7ff7346a7164'
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $archive -ErrorAction Stop).Hash -ne $expected) {
    throw 'D1 モデルの SHA-256 が一致しません'
}
```

### ブラウザの回帰試験

JavaScript の構文検査には Node.js を使います。画面の試験には Python 版 Playwright と Google Chrome を用意してください。各試験はループバック上の一時 HTTP サーバーと模擬アームを使います。起動用の cmd や実機のサーバーは使用しません。

```powershell
node --check go2_remote/web/arm.js
python -B -m tests.arm_browser_test
python -B -m tests.d1_local_browser
python -B -m tests.d1_program_browser
```

## 練習モデルを開く

Windows の **`Start-Go2-Arm-Practice.cmd`** が練習専用の入口です。`Start-Go2-Arm.cmd -Offline` を呼び出し、接続先を渡さずに表示サーバーを起動します。コンソールに出たローカル URL の `/arm` を開いてください。ポートは通常 8096、使用中なら 8097 です。

- WSL の Ubuntu 24.04 に ROS 2 Jazzy、RViz2、`robot_state_publisher`、`rclpy`、`ros-jazzy-rmw-cyclonedds-cpp` を用意します。
- 描画には Pillow（XCB 対応）、PyYAML、Xvfb、xauth、xdotool、x11-xkb-utils が必要です。メッシュ判定には WSL の Python でも上記ライブラリを読み込めるようにします。
- `deploy/start-arm.ps1` → `deploy/run-arm.sh` → `go2_remote/arm_rviz.py` の順に起動します。表示用の DDS はループバックに限定されます。描画設定は `deploy/d1.rviz` にあります。

練習では単軸や多軸の動作順を画面で確認できます。J1・J2 のサンプル姿勢は練習用の合成例です。実機への復帰目標には使いません。

## 実機接続との境界

`Start-Go2-Arm.cmd` の通常起動と `Start-Go2-Arm-WiFi.cmd` は実機接続用です。`Start-Go2-Arm-Observe.cmd` は観測専用ですが、機体との通信を伴います。いずれもオフライン試験には使用しません。接続が必要な場合の `config.d1.example.json` から `config.d1.local.json` への設定方法は[ローカル設定](d1-local.md)を参照してください。鍵や認証情報はリポジトリの外で管理します。

通常の Go2 操作、カメラ配信、録画と D1 の画面は HTTP サーバーの実装を共有します。D1 の `/arm` と `/api/arm` はアーム用の表示処理を渡して起動したサーバーが扱います。通常の Go2 サーバーの `/arm` は閲覧端末の 8096 番に転送されます。8097 番を使用中なら、アームのコンソールに出た URL を直接開いてください。

## 制御コードをたどる

| 調べたい内容 | 主なファイル |
|---|---|
| ブラウザと API | `go2_remote/web/arm.html`、`arm.js`、`arm.css`、`go2_remote/server.py` |
| モデル表示、角度変換、版情報 | `go2_remote/arm.py`、`go2_remote/arm_rviz.py` |
| 単軸の制約、保持、軌道、追従監視 | `go2_remote/d1_jog.py`、`go2_remote/d1_local.py` |
| 多軸の経路と区間遷移、自己干渉 | `go2_remote/d1_program.py`、`go2_remote/d1_sequence.py`、`go2_remote/d1_fold.py` |
| 操作権、区間ごとの記録 | `go2_remote/d1_owner.py` |
| 通信元と J6 の照合、ブリッジ生成 | `deploy/d1-identity.py`、`go2_remote/d1_transport.py` |
| Jetson 側の制御と DDS | `deploy/d1-channel.py`、`deploy/d1-channel.c`、受信確認用の `deploy/d1-feedback.sh` |

版は `/api/arm` の `runtime.build` と `runtime.revision` で確認します。画面更新用のカウンターとは別です。制御時刻の基準は `runtime.clock` で確認できます。

### PC と Jetson の役割

PC は経路を確認し、区間ごとの目標・速度を渡して操作の継続を通知します。Jetson 側の `LocalRun` が指令を刻み、実測と応答を使って保持、追従、逆行、停滞、到達を判定します。多軸では共通の軌道から各軸の目標を求め、時間指定付きの単関節指令を順に送ります。設定速度は 2・5・10°/秒です。各軸の実速度や到達時刻には差が生じます。

接続時の `bridge_script()` は Python と C のソースをまとめて一時ディレクトリで扱うシェルスクリプトを生成します。IDL はコード内の定義から `Arm.idl` を生成します。Jetson 側では `idlc`、GCC、Cyclone DDS のヘッダーと `libddsc`、Python 3 を使用します。生成物や SDK 一式を Git に追加する必要はありません。オフライン試験は生成したスクリプトの内容を確認し、機体上では実行しません。

### revision 12 の確認点

- **保持と非操作軸**　J0〜J5 のうち動かさない範囲内の軸に現在角で保持を要求します。区間開始角と保持要求角の両方からの変位を監視し、絶対差の小数部を切り捨てた結果がいずれか 1° 以上で停止します。前回の測定値との差だけが小さくても、累積変位は検出されます。可動範囲や静止の検査は別に行います。
- **記録**　`segments` 内の `hold_axes` は保持の予定、各イベントの `holding` は要求した軸、`hold_ready` は準備完了の判定、`step` はその時点の指令です。保持の準備が通っても、負荷を支え続けられる保証はありません。
- **多軸**　左右スイング、リーチ、手首の回転の各デモは準備と往復の区間に分かれます。`d1_sequence.py` で区間ごとの到達誤差と次の経路を判定します。J4 の復帰には専用の条件があります。大きく範囲を外れた値は丸めて通しません。
- **J6**　関節角とサーボ角の自動照合は読み取り用です。一致だけで爪の保持や書き込みを許可しません。標準の多軸制御は J0〜J5 を対象とし、J6 の実測角をモデルの爪幅には変換しません。
- **モデルの限界**　`joint_positions` は表示と干渉判定で J0 の符号を反転します。実機への指令と記録は実機座標のままです。モデルの自己干渉検査には Go2 本体、周囲の障害物や配線が含まれません。通常の単軸角度指定には経路の自己干渉検査がありません。

「送信停止」や Esc は次の指令を止めます。送信済みの動作を途中で止める非常停止機能はありません。オフライン試験では実機の保持力、停止距離、通信遅延、各軸の実速度は検証できません。
