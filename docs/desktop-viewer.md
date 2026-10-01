# デスクトップ配信（2026-10-01）

Go2のセンサー版8090から、表示品質に合わせて縮小したJPEGと表示点数に間引いたXYZ点群を受信し、デスクトップからWeb配信する。ROS 2の異なる版を直接通信させる必要はない。最新の起動・復旧手順は [remote-recovery.md](remote-recovery.md)、測定結果は [video-optimization.md](video-optimization.md) を参照。

```text
Go2 Foxy / 127.0.0.1:8090
  → Tailscale上のSSH
  → WSL / 127.0.0.1:19090（トンネル入口）
  → WSL / 127.0.0.1:8091（デスクトップアプリ）
  → このPCのブラウザ
```

## 起動と終了

WSL/Linuxのリポジトリから実行する。SSH公開鍵の登録とホスト鍵照合は事前に済ませる。Go2側では既存センサー版を起動しておく。

```bash
# Pillowが未導入の場合だけ、仮想環境内でインストールする。
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-desktop.txt

bash deploy/run-desktop.sh unitree@<GO2_TAILSCALE_IP> ~/.ssh/<専用鍵>
```

`http://127.0.0.1:8091` を開く。今回のWindows/WSL環境ではWindowsブラウザから到達確認済み。別のPCでも同様に到達するとは仮定しない。

`GO2_DESKTOP_PORT` / `GO2_TUNNEL_PORT` / `GO2_CONTROL_TUNNEL_PORT` でポートを変更できる（既定8091/19090/19091）。映像と操作に別々のSSHプロセスを使う。既存ポートを横取りしない。各SSHとアプリは終了時に2秒後に再試行する。Ctrl+Cで、このスクリプトが起動したアプリとSSHだけを終了する。

既存のSSH転送を利用する場合は、サーバーだけでも起動できる。

```bash
python3 -m go2_remote --desktop-upstream http://127.0.0.1:18090 --port 8091
```

起動方式を二重に実行しない。Go2の`--sensors`、従来のROSなしモードも継続利用できる。`--sensors`と`--desktop-upstream`は併用不可。

## 移行した処理と残る処理

| 処理 | 実行場所 |
|---|---|
| カメラ取得、元JPEG生成、L2のROS購読・XYZ抽出 | Go2 |
| 閲覧品質に合わせたJPEG縮小・再圧縮、点群の表示点数制限 | Go2（Wi-Fiへ送る前） |
| JPEG検証、同時要求の共有、点群の検証・上限確認 | デスクトップ |
| 閲覧UIとAPIの配信 | デスクトップ |
| 花検出、RealSenseの点群蓄積・地図・3D画像生成 | 引き続きGo2の既存go2-map |
| XYZ点群の回転・拡大描画 | ブラウザ |

Go2→PCのJPEG通信量も減らす。PC側での二重のJPEG変換は行わない。自動モードは省通信画質480px/品質50・最大6fps、応答低下時は3fpsに抑える。Go2全体のCPU負荷低減は達成したとは扱わない。既存の花検出・地図生成は維持している。

## 通信と鮮度

- アプリ到達とGo2上流到達を別表示する。どちらも撮影鮮度の証明ではない。
- Go2側の点群ageに上流要求の往復時間全体を保守的に加算し、2秒以上なら点を返さない。PC/Go2の壁時計差には依存しない。
- 映像の撮影時刻は引き続き未取得。配信元が古い画像を再送する事象は未検知。
- センサーは上流GET、明示的に有効化した操作は別経路のPOST。転送先はループバックに限定し、HTTPリダイレクト・環境プロキシを使わない。サイズ、待ち時間、同時読取数を制限する。
- 異常時は過去のJPEGを使い回さず502を返す。操作未指定の場合はPOSTを拒否する。
- 同一映像への同時要求とGo2上の変換結果を共有する。複数ブラウザ間の帯域公平制御は未実装。

## 検証

```bash
python3 -m unittest discover -s tests -v
python3 tools/check_desktop.py --url http://127.0.0.1:8091
```

後者は実機の前面/RGB/Depth各3品質とL2を少数回読む。取得画像・点群座標は保存せず、結果JSONにサイズ・ハッシュ・点数だけを出す。実行時は実験保存ルールに従う。今回、Windows/WSL双方で20テスト成功、実機9画像のJPEGデコードとL2受信成功。今回作ったトンネルの短時間停止で古い映像が消え、上流応答なしの表示になり、復旧後の映像・点群再表示まで確認した。別ポートで起動・終了し、終了後にアプリと転送の両ポートが閉じることも確認した。

## ノートPCへの入口

ユーザー承認を受け、2026-10-01にデスクトップの8091番をTailscale ServeのTCP転送で有効化済み。アプリ本体は引き続きループバックだけで待ち受ける。ノートPCも共有先と同じTailscaleアカウントで接続する。

```bash
# WSL上で、承認後にのみ実行する。
sudo tailscale serve --bg --tcp=8091 tcp://127.0.0.1:8091
tailscale serve status
# 取り消す場合、このポートの設定だけを停止する。
sudo tailscale serve --tcp=8091 off
```

アクセス先は `http://<デスクトップのTailscale IP>:8091`。Tailscaleのアクセス規則で許可された端末から利用できる。アプリ独自のログインはなく、閲覧権限はTailscale側に依存する。Funnelは利用しない。ノートPCからのサイト表示・映像接続は、10月1日にユーザーが成功を確認。

今回の入口は `http://100.74.225.72:8091/`。WSLからこのIPのAPIを開き、デスクトップモードとGo2上流への到達を確認済み。これは別端末からの検証ではない。確認時、WSLのTailscaleに`/etc/resolv.conf overwritten`の警告が出た。数値IPの通信は成功しているが、DNS設定は変更しておらず、名前解決の継続安定性は未確認。

## 次の重い処理の移行

2026-10-01の読み取り調査で、Go2は`/opt/ros/foxy`と`noetic`、研究室WSLは`/opt/ros/jazzy`。既存`launch_rs_map.sh`はFoxyを読み込む。JazzyでGo2用バイナリや`unitree_go`メッセージをそのまま利用しない。

`/home/unitree/rs_map_mjpeg.py`の`capture_loop`はRealSense D435iを640×480/15fps、color bgr8・depth z16で開き、colorにdepthをalignする。`depth_scale`とintrinsicsを取得して深度をmに変換した後、花検出・点群蓄積・JPEG化を同一プロセスで実施する。現在のRGBは検出描画後、Depthは疑似カラーなので、受信JPEGだけではこの処理を移せない。

次に必要な取得側の変更は、描画前のRGB、aligned depthの数値、depth_scale、intrinsicsと歪みモデル、各フレームの撮影時刻・時刻ドメイン・連番、受信時刻、鮮度付き自己位置を取り出すこと。座標系と取付変換を明示し、最初はセンサー座標系で照合する。

RealSenseは既存プロセスが占有するため、別プロセスで無断に開かない。既存ファイルの別コピーに出力を追加し、変更内容・切替手順・元サービスへの戻し方を準備したうえで、承認された短時間停止で切り替える。既存launchには別カメラプロセスの`pkill`があるため、そのまま実行しない。花検出重みはGo2に存在するが、この変更ではコピー・GPU推論実行をしていない。

### ノートPCでの確認結果

最初のタイムアウト時はノートPCがTailscale未ログインだったとユーザーが確認。ログイン後、端末一覧にノートPCが加わり、デスクトップからのTailscale疎通も成功。その後ユーザーから、ノートPCでサイトを開き映像接続できたとの報告を受けた。ノートPC画面をエージェントが直接検証したわけではなく、表示ソースごとの動作・点群・長時間安定性・学外回線での性能は未確認。
