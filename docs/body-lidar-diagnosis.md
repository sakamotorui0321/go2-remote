# 本体LiDAR表示の診断（2026-10-01）

本体点群のライブ表示は未達。L2 `/unilidar/cloud` は約12Hzで受信できるが、本体用 `/utlidar/*` は別経路。

## 確認した原因と限界

- RobotState APIのServiceList（1003）でunitree_lidarはstatus=1だった。
- ユーザー承認後、ServiceSwitch（1001、対象unitree_lidarのみ、switch=1）でstatus=0となり、cloud/cloud_deskewed送信元とswitchの受信者が現れた。
- 起動後も8秒間で本体点群0件、L2は97件。別途10秒間のON要求20回でも本体点群0件。
- LidarStateは5秒間に23件受信。cloud_frequency=0、cloud_size=0、imu_frequency=0、serial_recv_stamp=0、serial_buffer_read=0。firmware_version空、回転速度はinf。error_state=0でもセンサー正常の根拠にならない。
- 圧縮点群の公式SDK型はwidthがuint16[3]。Go2既存型に不足していたため、独立ワークスペースでこの型だけ生成した。15秒購読で0件。既存ROSインストールは変更していない。
- 点群が出なかったため、サービスはswitch=0で元のstatus=1へ戻した。走行・姿勢・運動サービスは変更していない。

機器側のL1入力停止、配線、センサー交換等は未判定。物理的に回っているLiDARの場所をユーザーへ質問中。L2を本体点群として代用・再分類しない。

## 実装

本体の購読先を `/utlidar/cloud` 優先、`/utlidar/cloud_deskewed` を予備に変更。中継APIは実際のトピックを保持し、別センサーの混入を拒否する。受信時刻から2秒で点群を非表示にする従来仕様を維持。

コード変更後の既存32テスト成功、追加した実トピック保持・別センサー拒否テストを含むdesktopの12テスト成功。Go2の一時8095でHTTP応答を確認したが、点群はwaiting。候補プロセスは終了済み。本番8090/8091は切り替えていない。

試験用ワークスペース：`/home/unitree/go2-lidar-probe-20261001`。ソースとログを保持。起動時に自動sourceされない。

参照：[公式VoxelMapCompressed定義](https://github.com/unitreerobotics/unitree_sdk2/blob/main/include/unitree/idl/go2/VoxelMapCompressed_.hpp)、[公式RobotStateClient](https://github.com/unitreerobotics/unitree_sdk2_python/blob/master/unitree_sdk2py/go2/robot_state/robot_state_client.py)。
