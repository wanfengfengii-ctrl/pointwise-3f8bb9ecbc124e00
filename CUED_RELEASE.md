# 凭现场提示发行

前场和下一场是不同场次。前场已绑定同节目的正式版，投影台从它的固定读单取提示。同一节目最多办成一次凭现场提示发行，普通发行仍按原规则办理。

## 馆端办理

`POST /v1/cued-release` 的请求示例为 `{"request_id":"R1","draft":"revised","edit_count":1,"reference_screening":"front","display_id":1,"next_screening":"next"}`。办理号、草稿和场次使用已有标识格式。`edit_count` 是非负整数，`display_id` 是投影台分配的正整数。申请受理后所用稿面固定，后续普通草稿编辑仍可办理。旧显示任次、前场串件、已开场的下一场以及同节目再次申请凭现场发行均为资格冲突。

办成的 POST 返回 201。原参复领使用相同状态码及内容。结果包含 `request_id`、`edition`、`program`、`draft`、`edit_count`、`reference_screening`、`display_id`、`next_screening`。`GET /v1/cued-release?request_id=R1` 只查看，办成返回 200 和同一结果，确证拒办返回 409（保留原错误码与诊断；未知引用的原始 POST 仍返回 404，未登记的号 GET 返回 404），已受理但结果未明返回 202，未登记的号返回 404。该办理返回 202 时提供 `request_id`，可凭原请求续办。同号异参返 409 且查单不推进。仍欠结果时，涉事翻页、同节目普通发行及指定场首开也可返回 202，已成立的原执仍可复领。同一节目至多办成一次凭现场发行；拒办也占用该节目的名额，只有原 `request_id` 的同参复领例外。

发行结论以实际生效的先后为准。翻页或指定场的首开已经在先，后到的裁决不得使该申请生成正式版。已经办成的发行仍约束指定场，即使成功应答丢失或以后另有普通新版。原 `POST /v1/screenings` 首开时可只给 `screening`，也可显式指定办成的版号。待核的指定场尚无可签的首开读单，确定拒办后恢复原接口的资格。首开后的读单按原规则固定。节目查版沿用 `GET /v1/read?program=P`，已裁决采用的正式版进入 `editions` 并成为当时的 `current_edition`。若发版结果未明且无法确定当前版，可返回 202。已签读单与旧版继续按原选择器查询。

## 投影台现场入口

| 方法与路径 | 请求及结果 |
| --- | --- |
| `POST /v1/display-mount` | `{"read_list":1}`。读取并装妥馆端固定读单，返回 `screening`、`edition`、`read_list`。 |
| `POST /v1/display` | `{"screening":"front","turn_id":"turn-a","cue":"A"}`。成功执行一次显示并返回实显原执，包含 `display_id`、`turn_id`、`screening`、`edition`、`read_list`、`cue`。同场同号同参复领原执，异参返回 409。 |
| `GET /v1/display?screening=front` | 查看当前实显，无实显返回 404。 |
| `GET /v1/display?display_id=1` | 查看该任次原执，即使屏上已换为别页。 |

实显操作和查询成功均返回 200。装妥后在投影台库重开可继续使用原读单和原执。前场原读单含 `A`「请坐」及 `B`「开场」时，先亮 A 得任次 1、再亮 B、最后重亮 A。拿任次 1 办复场发行须被拒，节目查版仍只列原版。另一场演练中 A 仍亮着，下一场尚未首开，办成后请求原版首开应被拒，空着版号首开应收到新正式版的读单。

## 运行与演练

原馆端服务和样例的命令见 README。配对运行可用 `python3 -B -m projection.rehearsal serve --port 8080`。启动信息给出馆端和投影台地址。用 `--state` 指定一个已存在的目录，便可沿用其中两份库重开。馆端通过 `CUED_PROJECTOR_URL` 获知投影台地址。也可单独运行 `python3 -B -m projection.display --db projector.sqlite --archive http://127.0.0.1:8080 --port 8081`。

`python3 -B -m projection.rehearsal probe` 在新库中演练普通发行、实显变化、原开场及投影首执复领。转发夹具可在对端已经处理请求后暂扣或丢弃该次 HTTP 应答，直接从投影台操作仍可读到实际现场结果。交付后的运行清单应能核验条件发行和复场首开，并演示真实业务响应。核验不符时以非零状态退出。
