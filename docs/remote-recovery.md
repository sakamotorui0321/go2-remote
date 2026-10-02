# 外出前の起動と遠隔復旧

デスクトップを配信拠点として使う。Go2とデスクトップが起動してTailscaleにつながれば、ノートPCではブラウザを開くだけでよい。Go2の電源投入そのもの、Wi-Fi圏外、PCの電源断・スリープはこのコードから復旧できない。

## 出発前：デスクトップ

ノートPCから両方を起動する手順は [README](../README.md#ノートpcからgo2とデスクトップを起動する) を参照。現在のPCには `Go2RemoteViewer` タスクを登録済みで、`ssh -p 2222 agono@100.74.225.72 'schtasks.exe /Run /TN Go2RemoteViewer'` で起動できる構成。Windowsのagonoユーザーはログインを維持する（ロック可）。ノートPCからのSSH認証は別途必要。

リポジトリ直下の `Start-Go2-Viewer.cmd` をダブルクリックするか、PowerShellで次を実行する。起動したウィンドウは閉じない。

```powershell
cd 'C:\Users\agono\OneDrive\ドキュメント\ChatGPT\Go2_遠隔'
.\deploy\start-desktop.ps1
```

WSL内のサイト、映像用SSH、操作用SSHを起動する。Go2がOFFでもサイトを保ち、各SSHは復帰を待つ。各子プロセスが終了した場合は2秒間隔で再起動する。WSL自体の終了時はWindows側が5秒後に再起動する。PCのスリープ・シャットダウン設定はこのコードでは変更しない。Windows起動時の既存Startupショートカットも同じスクリプトを使うが、実際のWindows再起動試験は未実施。

すでにサイトが起動していれば二重起動しない。ローカル確認は `http://127.0.0.1:8091/`。ノートPCは許可済みTailscaleにログインして `http://100.74.225.72:8091/` を開く。

## Go2の起動・復旧：ノートPCから

自動起動設定が入っているため、Go2の電源投入後、内部LANの設定が落ち着くまで待つ。最低90秒、DHCP再試行がある場合は3〜4分程度かかる場合がある。サイトで応答しなければ、ノートPCのSSH端末から以下を実行できる。Go2の画面・キーボードは不要。

```bash
# 状態確認
ssh unitree@100.121.105.12 'systemctl --no-pager status go2-remote.service'
# サイトが停止しているときの起動
ssh -t unitree@100.121.105.12 'sudo systemctl start go2-remote.service'
# サイトだけ再起動
ssh -t unitree@100.121.105.12 'sudo systemctl restart go2-remote.service'
# 内部LAN・センサーも含めて復旧
ssh -t unitree@100.121.105.12 'sudo systemctl restart go2-remote-network.service go2-remote.service && sudo systemctl start go2-l2.service go2-camera.service go2-mjpeg.service go2-map.service'
```

sudoパスワードは表示された端末内で入力する。スクリプトには保存しない。復旧前に移動ボタンを離す。最後のコマンドは映像・センサー配信を一時的に再起動する。静歩行自動設定の登録後は、そのOS起動中にまだ未実行の場合だけ1061を送る。走行指令は送らない。再起動後に操作権限を引き継いだり、自動で動き出したりはしない。

PowerShell用の同じ操作も同梱している。ノートPC側ではそのPCで使用しているSSH鍵・設定を使う。

```powershell
.\deploy\manage-go2.ps1 -Action Status
.\deploy\manage-go2.ps1 -Action Start
.\deploy\manage-go2.ps1 -Action Restart
.\deploy\manage-go2.ps1 -Action Recover
```

このデスクトップからは末尾に `-UseWsl` を付け、登録済みWSLの鍵を使う。ノートPCにこのデスクトップの秘密鍵をコピーする必要はない。

## 障害の切り分け

1. サイト自体が開かない：ノートPCのTailscaleログイン、デスクトップの電源・スリープ・Windowsログインを確認する。ノートPCから `ssh -p 2222 agono@100.74.225.72 'schtasks.exe /Run /TN Go2RemoteViewer'` で起動する。デスクトップへのSSHも接続できない場合、Go2のSSHだけではPCを復旧できない。
2. サイトは開くが「Go2応答なし」：Go2の電源とTailscale接続を確認。SSHもタイムアウトならサービス再起動コマンドは届かない。Go2の電源・ネット接続が戻るまで待つ。
3. SSHは通るが映像が出ない：`Status`、`Restart`、改善しなければ `Recover` の順で実行する。
4. 遅い：転送品質は既定の「自動」または「省通信」。停止期限を伸ばして接続切れを隠さない。

サイトから任意のシェルやsudoコマンドを実行する機能は設けていない。管理操作は既存SSHを利用する。

## 検証の範囲

2026-10-02の電源再投入後、SSH・サイト・正面/RealSenseの映像は復帰した。外付けL2用の192.168.1.2/24が欠落し、点群のみ待機していた。起動96秒後の補修完了後、NetworkManagerが199秒後に別の有線プロファイルへ切り替えたログがあり、アドレス消失との関連が強く疑われる。

起動処理はNetworkManagerのeth0接続完了を連続確認してからIPを補うよう修正した。追加の `go2-remote-network-guard.timer` は約30秒ごとに確認し、eth0が接続済み・先頭IPが192.168.123.18/24・未知のIPがない場合だけ、消えた192.168.1.2/24を追加して稼働中のgo2-l2を再起動する。正常時は何も変更しない。起動処理とはロックで重複実行を防ぐ。Wi-Fi、Tailscale、NetworkManagerプロファイルは変更しない。

ユーザーが更新版インストーラーを実行後、実際にIP補修と外付け点群の復帰を確認。複数回の定期確認でもL2/viewerのPIDが変わらないことを確認した。新しい起動待機処理を含む次の電源再投入試験は未実施。補修タイマーだけを停止するには `sudo systemctl disable --now go2-remote-network-guard.timer`。これはGo2全体や既存の起動サービスを停止しない。

SSH切断中のサイト維持・再試行と、PCアプリ異常終了時の再起動は模擬試験で確認済み。Go2のsystemd自動起動登録は完了済み。遠隔Start/Recoverコマンド単独の実操作と、学外回線・走行中の操作感は未確認。

同日10:38頃の再起動では、新しい待機処理が起動約213秒後に完了し、追加操作なしでSSH・サイト・映像・両内部IPが復帰した。起動3分時点ではviewerがまだ起動待ちだったため「Go2応答なし」と表示された。正面/RGBを各30秒確認し、各58要求中のエラーは正面1件、RGB0件。継続的な更新は確認できたが、再起動前の画面フリーズ原因は未特定（前回起動ログが永続保存されていなかった）。

## 再起動時の静歩行切替（2026-10-02追加）

ユーザーが前後左右・旋回を確認後、再起動時のStaticWalk自動設定を承認した。更新版を配置後、Go2のSSH端末で一度登録する。

```bash
sudo bash /home/unitree/go2-hold-4c0ee6a/deploy/install-go2-startup.sh
systemctl is-enabled go2-remote-gait.service
systemctl --no-pager status go2-remote-gait.service
journalctl -b -u go2-remote-gait.service --no-pager
```

`go2-remote-gait.service` はネットワーク復旧後、viewer開始前に実行する。最大45秒、最新の静止状態（水平速度0.03 m/s未満・旋回0.05 rad/s未満が0.5秒継続）とAPI受信者を待ち、1061のみ1回送信して応答0を確認する。速度・姿勢指令、操作権限取得は行わない。歩容設定で足の状態が変わる可能性はあるため、登録時は移動ボタンを離す。

`/run/go2-remote-gait/attempted` を送信前に排他的に作り、成功時のみ `success` を残す。RuntimeDirectoryは停止時も保持され、OS再起動時に消える。同じ起動中にviewerやサービスを再起動しても重複送信しない。応答不明時は自動再送せず、ログを確認する。マーカーを安易に消して再試行しない。

モード切替失敗だけで映像復旧が止まらないよう、viewerはこのサービスをWants/Afterで参照する。成功確認なしでもサイトは起動するので、歩行できない場合は上記ログで区別する。今回の登録前の既存サービスにはこの処理は含まれない。次の実機電源再投入での自動切替は未確認。

2026-10-02 11:39のユーザーによる登録後、gait service enabled、active(exited)、終了0、1061応答0を確認した。登録後の電源再投入試験は引き続き未実施。11:28のtimeoutログはリクエスト行未受信時にlog_messageが未定義pathを参照した二次例外で、サーバー全体の終了ではなかった。getattrで未定義を扱うよう修正し、空接続のタイムアウトをテストした。
