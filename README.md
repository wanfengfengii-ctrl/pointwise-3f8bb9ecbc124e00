# 石桥社区电影资料馆口述放映服务

放映员导入周末场的口述稿，编辑员编排提示，发行员根据校样核收。观众从固定版读单听读，收藏其中一段。在复场前重排口述后，观众仍可凭收藏找到原来的那一次口述，或领取封存摘录。

## 运行

需要 Python 3.11，仅用标准库。从项目根目录运行。

```sh
python3 -B -m playback.http_api serve --db /path/to/existing-directory/archive.sqlite --port 8080
python3 -B check_project.py
python3 -B -m playback.http_api demo samples/day.json
```

服务默认监听 `127.0.0.1`。数据库路径的父目录须已存在。使用同一文件重开会保留业务数据；再次导入同号节目按重复请求拒绝。标准回归入口由运行环境提供。也可从项目根目录直接运行 `python3 -B -m unittest discover`。演示使用独立临时库，按样例发送真实本地 HTTP 请求，检查预期字段并输出选定的实测响应。样例中 `save` 将响应字段记录为别名，后续请求体的 `$别名` 或路径的 `{别名}` 引用该值。

## 一个放映日

1. 放映员提交节目、口述轨和按原样保存的素材词数组。
2. 编辑员建草稿，把 `看左 看右` 按两次独立发生排入同轨提示。
3. 放映员校样，查看播放顺序、实际停顿和冲突。
4. 发行员核收并取得新正式版号。
5. 放映员为上午场绑定正式版，观众沿固定读单核对提示及原稿出处。
6. 观众从第二次出现的第一个词收藏到最后一个词。
7. 编辑员从旧版建草稿，拆分并移动第二次口述，发行复场版。观众可续听该版的两个相邻词；若之后在它们之间排入新口述，则交回封存摘录。
8. 收场后重开原数据文件，场次读单、正式版和原收藏仍可按号读取。

## HTTP 接口

所有 POST 接受 JSON 对象。节目、轨、素材、草稿、提示、场次标识为 1–64 字符，以 ASCII 字母或数字开头，后可含 ASCII 字母、数字、下划线和连字符。正式版号、收藏号及读单号由服务分配，使用响应中的正整数。词位从零起算。时间字段为整数毫秒。

| 方法与路径 | 请求及主要结果 |
| --- | --- |
| `POST /v1/programs` | `program`、`title`、非空 `tracks`。每轨为 `track` 和非空 `materials`，每份素材为 `material` 与非空字符串数组 `words`。返回节目和按轨列出的可编排素材。素材号在同一节目唯一。 |
| `POST /v1/drafts` | `action=create` 携带 `program`、`draft` 和可选 `parent_edition`。省略父版时起空稿。其余动作携带 `draft` 及下述参数。返回 `draft`、`program`、`parent_edition`、`edit_count` 和有序 `cues`。 |
| `GET /v1/preview?draft=D` | 返回草稿信息、有序 `cues`、`gaps` 和 `overlaps`。停顿项给出轨及起止毫秒，重叠项还给出两个提示号。 |
| `POST /v1/publish` | `{ "draft": "D" }`。返回 `edition`、`program`、`parent_edition`、`draft` 和正式发行时的 `edit_count`。发行后仍可继续编辑草稿，已发行件保持原样。 |
| `POST /v1/screenings` | `screening` 和 `edition` 用于开场。仅给 `screening` 可重领已有场次的读单。返回 `screening`、`edition`、`read_list` 和半开的 `range`。 |
| `GET /v1/read` | 三选一传 `edition`、`read_list` 或 `program`。前两者可附 `cue`，有 `cue` 时还可附 `word`。播放结果含冻结提示、词面及逐词出处。`program` 方式返回 `current_edition` 及按发行号排序的 `editions`。 |
| `POST /v1/capture` | `edition`、`start`、`end`。端点形如 `{ "cue": "B", "word": 0 }`。返回 `bookmark`、原版、原端点、词数组和出处。 |
| `POST /v1/resume` | `bookmark`、目标 `edition`。`kind=target` 给出目标版、轨和实际 `start`、`end`；`kind=original` 附原件响应。 |
| `GET /v1/original?bookmark=Q` | 读回原 `bookmark`、`edition`、`program`、`track`、`start`、`end`、`words` 和逐词 `sources`。 |

导入、发行、收藏成功返回 201，其余成功返回 200。错误返回 `error` 和 `message`，有诊断时另带 `details`。结构、词位、时间、跨节目或跨轨收藏等非法请求返回 400；未知节目、素材、轨、草稿、提示、正式版、场次、读单或收藏返回 404；重复标识或场次改绑另一版返回 409；空稿或重叠稿发行返回 422。失败的写请求整次回滚。

### 编辑动作

| `action` | 除 `draft` 外的字段 |
| --- | --- |
| `adopt`、`insert` | `cue`、`track`、`material`、`start_ms`、`end_ms`。可附 `from_word`、`to_word` 选取素材的半开词数组范围，默认取全部。`insert` 用于编排增补提示。 |
| `move` | `cue`、`start_ms`、`end_ms`。 |
| `split` | 原 `cue`、新 `left`、新 `right`、右片首词位置 `at`、时间切点 `split_ms`。一片可沿用原提示号。 |
| `copy` | 原 `cue`、新 `target`、`start_ms`、`end_ms`。复制件属于新发生。 |
| `delete` | `cue`。可同时给 `at`、`count` 删除选定词段，删尽时移除提示。 |
| `replace` | `cue`、`at`、`count`、同轨的 `material`，可附 `from_word`、`to_word`。被替换的词位退出词流，新词取得独立出处。 |

## 顺序、词位与出处

提示时间为 `[start_ms,end_ms)` 且 `0 ≤ start_ms < end_ms`。节目单按 `(start_ms, track, cue)` 升序。校样按轨报告所有正长度交集和相邻覆盖区间之间的正间隔。相接没有重叠或停顿，嵌套区间仍保留外层覆盖的末端。例如同轨 `[0,1000)`、`[100,200)`、`[300,400)`、`[1100,1200)` 的唯一停顿为 `[1000,1100)`。校样和发行使用同一计算。

逐词出处包含发生号 `occurrence`、该发生中的 `ordinal`、素材号 `material` 和素材中的 `material_word`。提示内词位依据冻结后的 `words`，拆分后各片重新从零定位，保留原词的出处。收藏要求两端同轨并按版内正序，含首尾词。续听匹配该轨实际播放词流中整段连续的原发生及词次；提示间时间停顿由校样单独报告。来自同一素材的另一次采用及复制都有独立身份。读单按固定版读取，续听和回退均不会更新原收藏。
