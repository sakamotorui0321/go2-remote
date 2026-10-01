# 外出前の起動と遠隔復旧

デスクトップを配信拠点として使う。Go2とデスクトップが起動してTailscaleにつながれば、ノートPCではブラウザを開くだけでよい。Go2の電源投入そのもの、Wi-Fi圏外、PCの電源断・スリープはこのコードから復旧できない。

## 出発前：デスクトップ

リポジトリ直下の `Start-Go2-Viewer.cmd` をダブルクリックするか、PowerShellで次を実行する。起動したウィンドウは閉じない。

```powershell
cd 'C:\Users\agono\OneDrive\ドキュメント\ChatGPT\Go2_遠隔'
.\deploy\start-desktop.ps1
```

WSL内のサイト、映像用SSH、操作用SSHを起動する。Go2がOFFでもサイトを保ち、各SSHは復帰を待つ。各子プロセスが終了した場合は2秒間隔で再起動する。WSL自体の終了時はWindows側が5秒後に再起動する。PCのスリープ・シャットダウン設定はこのコードでは変更しない。Windows起動時の既存Startupショートカットも同じスクリプトを使うが、実際のWindows再起動試験は未実施。

すでにサイトが起動していれば二重起動しない。ローカル確認は `http://127.0.0.1:8091/`。ノートPCは許可済みTailscaleにログインして `http://100.74.225.72:8091/` を開く。

## Go2の起動・復旧：ノートPCから

既存の自動起動設定が入っているため、通常はGo2の電源投入後約90秒以上待てばよい。サイトで応答しなければ、ノートPCのSSH端末から以下を実行できる。Go2の画面・キーボードは不要。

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

sudoパスワードは表示された端末内で入力する。スクリプトには保存しない。復旧前に移動ボタンを離す。最後のコマンドは映像・センサー配信を一時的に再起動するが、歩容変更・走行指令は送らない。再起動後に操作権限を引き継いだり、自動で動き出したりはしない。

PowerShell用の同じ操作も同梱している。ノートPC側ではそのPCで使用しているSSH鍵・設定を使う。

```powershell
.\deploy\manage-go2.ps1 -Action Status
.\deploy\manage-go2.ps1 -Action Start
.\deploy\manage-go2.ps1 -Action Restart
.\deploy\manage-go2.ps1 -Action Recover
```

このデスクトップからは末尾に `-UseWsl` を付け、登録済みWSLの鍵を使う。ノートPCにこのデスクトップの秘密鍵をコピーする必要はない。

## 障害の切り分け

1. サイト自体が開かない：ノートPCのTailscaleログイン、デスクトップの電源・スリープ、起動ウィンドウを確認する。デスクトップ側で上記起動コマンドを実行する。遠隔デスクトップ等でデスクトップへ接続できない場合、Go2のSSHだけではPCを復旧できない。
2. サイトは開くが「Go2応答なし」：Go2の電源とTailscale接続を確認。SSHもタイムアウトならサービス再起動コマンドは届かない。Go2の電源・ネット接続が戻るまで待つ。
3. SSHは通るが映像が出ない：`Status`、`Restart`、改善しなければ `Recover` の順で実行する。
4. 遅い：転送品質は既定の「自動」または「省通信」。停止期限を伸ばして接続切れを隠さない。

サイトから任意のシェルやsudoコマンドを実行する機能は設けていない。管理操作は既存SSHを利用する。

## 検証の範囲

SSH切断中のサイト維持・再試行と、PCアプリ異常終了時の再起動は模擬試験で確認する。Go2の既存systemd自動起動登録は完了済み。今回追加した遠隔Start/Recoverの実操作と、電池交換後の一連の復帰は、Go2が再接続できるときの確認が必要。
