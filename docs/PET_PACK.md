# 电子宠物形象包制作指南（自定义形象接口）

大肥译的电子宠物是 2D 桌宠：一个透明背景窗口 + 多段动画素材 + 可选的台词/声线。
内置「大肥鱼」提供正面、侧面和背面三种视角。也可以按本文格式制作自己的形象包，
在「设置 → 电子宠物 → 形象包」中导入。

<p align="center">
  <img src="../app/resources/pet/default/sprites/front.png" width="160" alt="大肥鱼正面">
  <img src="../app/resources/pet/default/sprites/side.png" width="160" alt="大肥鱼侧面">
  <img src="../app/resources/pet/default/sprites/back.png" width="160" alt="大肥鱼背面">
</p>

单击可互动，双击打招呼，拖动可移动，滚轮调大小。右键桌宠或打开系统托盘菜单可以隐藏桌宠。在「设置 → 电子宠物」中可以关闭联动，朗读功能仍可独立使用。

> 形象包只包含图片与 JSON，不执行任何代码；导入时会校验格式、路径和体积，单个形象包上限 60 MB。

---

## 1. 最快的做法：导出内置模板再改图

1. 打开「设置 → 电子宠物 → 形象包」，点 **导出模板…**，选一个目录；
2. 会得到 `my_pet_template/`：
   ```
   my_pet_template/
   ├─ manifest.json
   └─ sprites/
      ├─ front.png
      ├─ side.png
      └─ back.png
   ```
3. 用同样的画布比例、透明背景 PNG 替换 `sprites/` 下的图片；
4. 修改 `manifest.json` 里的 `id`（必填，小写字母/数字/`-`/`_`）和 `name`；
5. 回到设置页点 **导入文件夹…**，选择 `my_pet_template` 目录，然后点底部 **保存**。

> 直接把多张图片拖进模板也完全可以：只要在 `manifest.json` 的 `animations` 里登记文件名即可。

---

## 2. 目录结构

```
my_pet/
├─ manifest.json          必需，UTF-8 编码
└─ sprites/               素材目录，名字随意，路径写在 manifest 里
   ├─ idle_1.png
   ├─ idle_2.png
   ├─ happy.png
   ├─ drag.png
   ├─ sleep.png
   ├─ speak.png
   └─ turn_1.png ...
```

也支持把整个目录打成 `.zip` 导入（zip 根目录或唯一子目录里放 manifest.json 均可）。

---

## 3. manifest.json 字段

### 3.1 基础字段

| 字段 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `format` | string | ✅ | 固定 `"snaptrans-pet"`（为兼容改名前的形象包保留） |
| `format_version` | int | ✅ | 当前为 `1`；高于程序支持版本会拒绝导入 |
| `id` | string | ✅ | 2~40 位小写字母/数字/`-`/`_`，首字符为字母或数字，不能与内置包 `builtin_dafeiyu` 相同 |
| `name` | string | ✅ | 显示名称，最多 40 字 |
| `author` | string |  | 作者，最多 60 字 |
| `description` | string |  | 说明，最多 400 字 |
| `canvas` | object |  | 逻辑画布 `{"width": 340, "height": 320}`，默认 680×640；决定显示比例 |
| `default_scale` | number |  | 0.3~3.0，默认 1.0；内置「大肥鱼」为 0.9 |
| `animations` | object | ✅ | 动画片段，至少包含 `idle` |
| `lines` | object |  | 台词，见 3.3 |

### 3.2 animations（动画片段）

每个片段是一个对象：

```json
{
  "idle": {
    "frames": [
      "sprites/idle_1.png",
      "sprites/idle_2.png"
    ],
    "fps": 4,
    "loop": true
  }
}
```

| 字段 | 说明 |
| --- | --- |
| `frames` | 非空数组，最多 240 帧；元素是图片路径，或 `{"file": "sprites/x.png", "x": 0, "y": -4}`（x/y 为相对画布的像素偏移，可选） |
| `fps` | 0.2~30，单帧图片写 1 即可 |
| `loop` | 是否循环，默认 true |

程序会按状态选择片段，**缺失的片段自动回退到 `idle`**，所以最少只需要 `idle` 一张图就能用：

| 片段名 | 触发时机 | 说明 |
| --- | --- | --- |
| `idle` | 待机（默认） | 必需 |
| `idle_side` / `idle_back` | 待机时随机转头/看背面 | 可选，配合三视图会很生动 |
| `happy` | 被摸头、翻译完成庆祝 | 可选，配合心跳/爱心特效 |
| `drag` | 鼠标拖动中 | 可选，通常用侧面或悬空姿势 |
| `sleep` | 闲置到达「入睡时间」 | 可选，通常用背面/闭眼姿势 |
| `speak` | 朗读译文/气泡说话时 | 可选 |
| `turn` | 双击打招呼的转身动画 | 可选；没有则播放 `greet`，再没有就 `idle` |

> 程序还会自动叠加界面特效：开心时飘爱心、说话时飘音符、睡觉时飘 `Z`、被唤醒时冒 `!`，
> 这些不需要素材。`pet.idle_sleep_seconds = 0` 可关闭睡觉。

### 3.3 lines（台词）

```json
{
  "lines": {
    "pat": [
      "嘿嘿，好舒服～"
    ],
    "greet": [
      "你好呀！"
    ],
    "wake": [
      "唔…醒啦～"
    ],
    "sleep": [
      "Zzz…"
    ],
    "translate": [
      "翻译好啦～"
    ]
  }
}
```

键名固定，每条最多 40 句、单句最多 200 字；没写的键会使用程序内置的通用台词。

### 3.4 预留字段

* `voice`：预留给「按形象包绑定专属声线」，当前版本不读取；
* 其它未识别字段会被忽略，便于以后向后兼容。

---

## 4. 素材要求

- **格式**：透明背景 PNG（也支持 JPG/WEBP，但不建议——没有透明背景会显示成方块）；
- **比例**：同一形象包内所有帧建议使用与 `canvas` 相同的宽高比。程序会把每帧拉伸到画布尺寸，
  比例不一致会变形；
- **对齐**：建议所有帧的角色脚底/重心在同一条水平线上（内置素材按头部中心对齐），这样切换
  动作时不会“跳一下”；
- **分辨率**：建议素材为画布尺寸的 2 倍左右（例如 `canvas 340×320` 用 `680×640` 的 PNG），
  在 150%/200% 缩放的屏幕上更清晰；
- **尺寸**：单包所有文件合计 ≤ 60 MB；
- **版权**：自定义形象请使用自己拥有权利的素材。

---

## 5. 最小可用示例

```json
{
  "format": "snaptrans-pet",
  "format_version": 1,
  "id": "my_pet",
  "name": "我的宠物",
  "canvas": {
    "width": 240,
    "height": 280
  },
  "default_scale": 1.0,
  "animations": {
    "idle": {
      "frames": [
        "sprites/idle.png"
      ],
      "fps": 1,
      "loop": true
    }
  },
  "lines": {
    "pat": [
      "摸摸～"
    ]
  }
}
```

---

## 6. 安装、切换与删除

- **导入**：「设置 → 电子宠物 → 形象包 → 导入文件夹… / 导入 ZIP…」；导入只是把文件复制到
  `%APPDATA%\DaFeiYi\pets\<id>\`，不会联网；
- **切换**：在「当前形象」下拉框选择，点底部 **保存** 后立即生效；
- **删除**：「删除」按钮只删除用户包，内置包无法删除；也可以直接打开目录手动管理；
- **刷新**：手动修改 `%APPDATA%\DaFeiYi\pets` 下的文件后点「刷新」。

`config.json` 中对应配置：

```json
{
  "pet": {
    "enabled": true,
    "pack": "my_pet",
    "scale": 1.0,
    "always_on_top": true,
    "bubble": true,
    "translate_reaction": true,
    "interaction_voice": false,
    "idle_sleep_seconds": 300,
    "pos_x": 1600,
    "pos_y": 900
  },
  "tts": {
    "provider": "system",
    "voice": "",
    "rate": 0,
    "volume": 100,
    "auto_read": false
  }
}
```

朗读/声线配置在顶层 `tts` 段；旧版 `pet.voice`、`pet.speak_translation`、`ui.tts_*`
会在启动时自动迁移到 `tts`。

---

## 7. 声线扩展（应用级，与形象包解耦）

朗读与声线属于应用级功能，见 `app/voice.py`；当前默认使用 Windows SAPI 系统语音，
设置页「朗读」可选择系统语音、语速、音量，并按译文语言自动匹配默认声线。要接入自己的声线
（云端 TTS、本地神经网络语音、声音克隆等），在程序启动时注册 provider 即可：

```python
from app import voice

def speak_cloned(text: str, lang: str, profile: voice.VoiceProfile) -> bool:
    # 调用自己的 TTS 并异步播放；成功返回 True
    ...
    return True

voice.register_provider("cloned", speak_cloned)
```

注册后「设置 → 朗读 → 声线来源」会自动出现对应项；系统语音项仍可作为兜底。
形象包 manifest 里的 `voice` 字段仍是预留字段（不按形象包绑定声线），当前版本不读取。

---

## 8. 常见问题

| 现象 | 原因 / 解决 |
| --- | --- |
| 导入时提示「缺少 manifest.json」 | 选择了外层目录：应选择包含 manifest.json 的目录，或把 zip 打对 |
| 提示「路径越界」 | `frames` 里用了 `../` 或绝对路径，只允许包内相对路径 |
| 提示「缺少精灵图片」 | manifest 里的文件名大小写/目录与实际不一致 |
| 提示「不是有效的 zip」 | 压缩包损坏或后缀不是 .zip |
| 导入成功但看不到变化 | 需要点「保存」；或当前选择仍是旧形象包 |
| 形象显示变形 | 帧的宽高比与 `canvas` 不一致 |
| 形象显示成方块/带白底 | 图片不是透明背景 PNG |
| 切换动作时角色跳动 | 各帧角色位置没有对齐（建议按脚底或头部基线对齐） |

日志位置：`%APPDATA%\DaFeiYi\logs\dafeiyi.log`。
