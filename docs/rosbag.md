# ROS 2 bagによる記録と検証

直接接続画面の「ROS 2 bagで記録・検証」で対象を選び、「bag記録開始」を押します。「記録／再生停止」でファイルを確定します。動画録画とは独立しており、ブラウザやSSHを閉じてもGO2側で記録が続きます。保存済みbagを選んで「件数・内容を確認」を押すと、実際に収録したトピック・型・件数・記録時間が表示されます。選択しただけで未配信のトピックは記録されません。

保存先は `/home/unitree/go2-recordings/rosbags/bag-UTC日時-ID/data/`。rosbag2のSQLite3（`.db3`）と`metadata.yaml`を保存し、512 MiBごとに分割します。空き容量が1 GiBを下回ると停止します。古い記録を自動削除しません。電源断では最後のデータやメタデータが未完了になる可能性があるため、バッテリー交換前に停止してください。再起動後に自動記録はしません。

現時点の選択肢は `/unilidar/cloud`、`/unilidar/imu`、`/sportmodestate`、`/tf`、`/tf_static`、`/camera/image/raw`、`/utlidar/cloud`、`/utlidar/cloud_deskewed` です。実機の操作要求は対象外です。点群を間引かずROSメッセージとして保存しますが、DDSの転送・CPU・ディスク負荷による欠落はあり得ます。数値深度やYOLO検出結果は現在のGO2環境に対応するROSトピックがないため、この機能だけでは収録されません。RGB/DepthのHTTP動画録画と併用できます。

## 再生

「検証用に再生」で0.5・1・2倍速を選べます。再生終了時に自動停止します。記録と再生は同時には実行できません。再生は **ROS_DOMAIN_ID=77、localhost・loopback限定** で行い、ライブ操作・ライブ画面の領域へ配信しません。画面の上部は引き続きライブ映像です。

GO2のUbuntu端末で、現在稼働中のリリースディレクトリに移動し、同じ環境の検証ツールを起動します。

```bash
cd "$(systemctl show go2-remote.service -p WorkingDirectory --value)"
source /opt/ros/foxy/setup.bash
source /home/unitree/cyclonedds_ws/install/setup.bash
source /home/unitree/autonomy_stack_go2/install/setup.bash
# 再生中に、隔離された領域のIMUを確認
python3 -m go2_remote.bag_review ros2 topic echo /unilidar/imu --qos-reliability best_effort
# またはUbuntuの画面上でRVizを起動（インストール済みの場合）
python3 -m go2_remote.bag_review rviz2
```

RVizでPointCloud2表示を追加し `/unilidar/cloud` を指定します。受信のReliabilityはBest Effortにします。Fixed Frameはbag内のPointCloud2の`header.frame_id`に合わせます（今回の機体では`unilidar_lidar`）。座標変換がないbagでは地図座標への統合はできません。Foxyの今回のplayerには`--clock`がないため、`use_sim_time`や時刻同期が必須の解析には追加の対応が必要です。RViz表示自体は今回未検証です。

別のROS 2対応PCで検証するときはbagフォルダー全体をコピーし、同じメッセージ型（特に`unitree_go`）を用意してください。このWindows PCだけでROS/RVizが使えるようにする設定は含みません。

`record.log` / `play.log`にrosbag2の出力が保存されます。メタデータのないbagは画面から再生できません。突然の電源断後は原本を保持し、コピー上で復旧してください。

## 実機確認（2026-10-16）

約5.25秒で5,456件（IMU 1,309・点群62・TF 2,468・カメラ60・姿勢1,557）を保存し、停止後のmetadataとSQLiteを確認しました。本体LiDARは0件でした。隔離したdomain 77内で0.5倍再生し、別プロセスのIMU購読で1,218件を受信しました（試験時間を区切ったため全件一致の検証ではありません）。ライブ操作への指令は送っていません。長時間記録・電源断復旧・RViz表示は未検証です。

## SSH切断と全対象の試験（2026-10-16）

動画とbagを同時に開始後、PCのSSH接続が0本の状態で約47秒間放置し、再接続時に両方が同じIDで記録を継続していることを確認しました。動画は各33フレームから220フレームに増え、合計660フレームを全件デコードできました。約55秒の試験で外付け点群JSONLは218件、本体LiDARは0件でした。Wi-Fi自体の遮断や長時間運用の試験ではありません。

全対象bagをCycloneDDSで再生したところプロセスが異常終了したため、再生と検証ツールの通信実装をFast DDSへ変更し、先読みキューを100メッセージに制限しました。同じ2分割bagを2倍速で最後まで再生し、別プロセスで全5種のトピックを受信しました。best-effort受信のため保存件数との完全一致は保証しません。ライブ記録側の通信実装は変更しません。
