# 長押し移動と再起動復旧（2026-10-01）

## 実装と現在の適用状況

目標座標ではなく、機体座標系の速度を長押し中に送る。前後0.15 m/s、左右0.10 m/s、旋回0.30 rad/s。Go2上の20 Hzループで加速を約0.3秒に制限し、停止要求は加速制限を通さずゼロにする。小刻みな動きの原因は未特定であり、これだけで改善するとは未確認。

PCの8091サイトには操作UIを反映。21:39頃にGo2のSSHが復帰し、commit `4c0ee6a`を`/home/unitree/go2-hold-4c0ee6a`へ配備した。転送前後のアーカイブSHA-256が一致。Go2のPython 3.8でcompileallと制御テスト10件が成功。実機指令は一度も送信していない。独立した18091の模擬サーバーでUIを確認した。

Go2の`/api/sport/request`は購読端点1件（Best Effort/Volatile）、既存DDS配信端点9件。端点の存在は指令の送受信を証明しない。新規実装のReliable publisherとはQoS互換。RequestPolicyのpriority/noreplyフィールドも既存Foxy環境で確認済み。

21:41にユーザーがsudoでインストーラーを実行。両起動サービスのenabled/active、eth0の123.18→1.2の順序を確認。PCの8091を経由し、模擬操作権限が期限切れで失効すること、正面とRealSense RGBのJPEG取得を確認した（画像の撮影時刻は未取得）。ROS指令の実受信・実走・バッテリー交換後の復旧試験は未実施。

既存`forward_m.py`にはBalanceStand後にTrotRun(API 1062)へ切り替える処理がある。以前の小刻みな動きの原因と断定はできない。新実装はこの変更を行わない。`joy_governor`、`forward_m`、`wander`等の対象プロセスは当該照会時点では見つからなかったが、MCU側DDS配信との競合は実機確認が必要。

`--control dry-run`はローカルバックエンドならROSを起動せず同じ制御状態遷移を試す。デスクトップモードではこのオプションは制御の中継を有効にするだけで、実機/模擬の選択はGo2側が決める。画面はGo2から返されたモードを表示する。実機への適用は、Go2側の`--control live`を明示的に指定したときのみ。

## 停止・再接続

- ボタン解放、pointercancel、フォーカス喪失、非表示、Esc、停止ボタンで当該画面の操作権限を返却。
- Go2の単調増加時計で400ms有効の操作権限を監視。期限切れ時にゼロを送信し、権限を無効化。監視周期50msとOSスケジューリング分の遅れがある。
- 応答ごとに一度だけ使用できるチャレンジを発行。遅延した要求・再送で無期限に延長できない。停止済み権限や再起動前の権限は再利用不可。
- ブラウザーは同時に1つのhold要求だけ送信。hold要求期限300ms。失敗すると当該操作を停止し、ボタンを離して押し直すまで再開しない。操作有効状態は維持する。フォーカス喪失も同様。ページ非表示、Esc、明示停止ではロックする。状態取得・arm・stopのブラウザー待ち時間は1000msだが、Go2の400ms失効は延長しない。
- 同時に操作できる画面は1つ。停止ボタンはこの画面の操作を解除するもので、別の操縦者・既存自律走行を強制停止する機能ではない。
- ローカルROS通信の断絶やGo2上のプロセス/OS停止では、この監視自体が動けない。機体側の無指令時停止は実機で未確認。非常停止の代替とはしない。
- 制御HTTPは同一Origin・専用ヘッダー・JSONのみ。ホストはlocalhost、loopback、Tailscale IPv4。公開インターネットには出さず、利用者制限は既存Tailscale ACLに依存する。

## ROS実装の根拠と適用前確認

公式[ROS2 SportClient](https://github.com/unitreerobotics/unitree_ros2/blob/master/example/src/include/common/ros2_sport_client.h)の`/api/sport/request`、[公式Python SDK](https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/unitree_sdk2py/go2/sport/sport_client.py)のMove API 1008（x/vx、y/vy、z/vyaw）を使用。姿勢・歩容・運動サービス設定は変更しない。

QoSはReliable/depth 1、有効期間150ms。搭載機の実際の購読QoS、Request型、既存joy_governor等との競合、運動モードを読み取り確認してから実機有効化する。Go2ではFoxyと既存CycloneDDS環境を使う。PCのJazzyを混ぜない。

## Go2起動設定（配備・初回起動済み、再起動試験は未実施）

リポジトリを`/home/unitree/`下の空白を含まない専用ディレクトリへ配備し、既存8090プロセスを確認してから次を実行する。sudo入力は本人の端末内で行う。

```bash
sudo bash deploy/install-go2-startup.sh
```

初回は`/etc/go2-remote/control.env`を`GO2_CONTROL_MODE=dry-run`で作成。既存設定は保存する。`go2-remote-network.service`は起動90秒後まで待ち、eth0が空なら192.168.123.18/24を追加し、保持を確認して192.168.1.2/24を追加。予期しないIPv4構成なら中止する。アドレス削除・NetworkManagerプロファイル変更は行わない。既存の4つのセンサーサービスを稼働中の場合だけ再起動し、その後viewerを起動する。

`go2-remote.service`は異常終了後3秒で再起動し、毎回操作権限なしで起動する。新しいWi-Fiへの接続、Tailscale再認証、OSが起動しない障害はこの設定では回復しない。起動90秒待機は既存Unitree初期化との競合を避ける暫定値であり、再起動試験で検証が必要。

戻す場合は追加した`go2-remote.service`と`go2-remote-network.service`を停止・無効化し、従来viewerを起動する。既存センサーサービスの自動起動設定は変更しない。

実機操作の承認後にモードを切り替えるには、配備先から`sudo bash deploy/set-control-mode.sh live`を実行する。閲覧・模擬へ戻す場合は引数を`dry-run`にする。変更は再起動後も保持されるが、操作権限は保持されず、ボタンを操作するまでは指令を送らない。モードの切り替えでサービスが再起動するため映像/APIが一時的に切れる。

## PC起動設定

`run-desktop.sh`はサイトを維持したままSSH切断時に2秒間隔で再試行。Go2復帰後に既存IP/8090へ接続する。IP・鍵は従来通り。プロセス終了時には自分で生成したSSH/HTTPプロセスだけを終了する。

`start-desktop.ps1`はWSLを前景プロセスで維持し、ランチャーの二重起動をMutexで防止する。WindowsユーザーのStartupに`Go2 Remote.lnk`を登録済み（ログイン時）。Windows起動だけで未ログインの場合、PCのスリープ/電源断では利用不可。

現在の手動プロセスからWindowsランチャーへの切替操作は自動承認レビューでブロックされたため未実施。ショートカットの実起動は未検証。解除時はこの追加ショートカットだけを削除すればよい。

## 検証

Python既存スイートと制御テストの計44件が成功。制御テストでは加速上限、通信期限切れ停止、古い指令の拒否、停止/遅延要求の競合、操作権限の排他、再起動前トークン拒否、Origin/DNS rebinding対策を確認。偽SSHによる切断中のサイト維持と再接続リトライも確認。

`node tests/control_ui_test.cjs`は解放がarm応答に先行するケース、blur後に古いhold応答が来るケース、通信失敗時のロックを模擬検証。ブラウザーでは模擬操作の有効化と解放時の停止要求表示を確認。bash構文検査済み。実際のROS受信、停止距離、歩行の滑らかさ、起動サービス、電池交換後の復旧は未検証。

操作改善後のUI試験では、blur・通信失敗で当該操作が停止し、操作有効状態を保つことと、遅延応答で自動再開しないことを確認。`select-static-walk.py`は別途承認された場合のみ使用する歩容切替用の単発ツール。`--apply`指定時にStaticWalk(1061)を1回送信して応答を照合する。通常サイトは引き続き歩容を自動変更しない。応答タイムアウトは変更失敗を意味しない。
