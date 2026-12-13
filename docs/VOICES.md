# 朗读与声线包

在翻译弹窗点「朗读」，再点一次可停止。也可以右键托盘图标，朗读上一次的译文。朗读和桌宠分别设置，隐藏桌宠不影响朗读。

## 选择声线

打开「设置 → 朗读」，选择声线、语速和音量，点「试听默认声线」。默认关闭自动朗读。开启后，过长的译文仍需手动朗读。

| 来源 | 如何准备 | 发送哪些内容 |
| --- | --- | --- |
| Windows 系统语音 | 默认使用。可自动匹配语言或选择已安装的 SAPI 语音 | 在本机合成 |
| 微软在线语音 | 选择自动匹配或指定音色，例如 `zh-CN-YunyangNeural` | 朗读文本发往微软在线服务，需要联网 |
| 本地 GPT-SoVITS | 另行安装引擎，准备有权使用的模型和参考音频 | 朗读文本、参考文本、文件路径等参数交给指定的接口 |
| HTTP / OpenAI 兼容 | 导入按目标服务填写的 `voice.json` | 文本、认证信息等发往配置的服务，可能计费 |

![系统语音、语速、音量和自动朗读设置](images/voice_settings.png)

声线包中的 `langs` 限制可用语言，例如 `["zh"]` 仅用于中文。目标语言不匹配时，程序会尝试回退到系统语音。即使翻译使用本机模型，在线朗读也可能把译文发到网络。

## 接入本地 GPT-SoVITS

1. 按 [GPT-SoVITS 项目说明](https://github.com/RVC-Boss/GPT-SoVITS) 在本机安装，先确认其自身可以完成合成。大肥译不含该服务、权重或声音样本。
2. 启动兼容 `api_v2.py` 的服务，确认本机地址和端口。使用服务期间请保持它运行。
3. 在「设置 → 朗读 → 管理声线」中点「新建 GPT-SoVITS 声线」。填写名称、引擎地址、参考音频和对应台词。需要切换权重时再指定匹配的 GPT 与 SoVITS 权重路径。
4. 保存后回到朗读页选中这条声线并试听。首次加载模型可能需要一点时间。

也可通过「导入声线包」加载下面的配置。示例使用与 `voice.json` 同级的 `refs` 目录，请换成自己的文件和真实台词。

```json
{
  "name": "本地中文朗读",
  "type": "gptsovits",
  "endpoint": "http://127.0.0.1:9880",
  "ref_audio": "refs/sample.wav",
  "ref_text": "这是参考音频中实际说出的句子。",
  "ref_lang": "zh",
  "text_lang": "auto",
  "text_split_method": "cut5",
  "langs": ["zh"]
}
```

常用可选字段有 `gpt_weights`、`sovits_weights` 和 `speed_factor`。相对路径在导入时按原配置所在目录解析。移动参考音频后请同步修改路径并重新导入。

## 网络声线示例

下面使用保留的示例域名，不会直接提供语音服务。请核对服务地址后再填写自己的参数，只使用来源可信的配置。请勿公开已填密钥的声线包。

### HTTP

`{text}` 和 `{lang}` 分别替换为朗读文本和语言。接口需直接返回音频字节。对象形式的 `body` 用于 JSON 请求，字符串用于文本请求。服务使用 GET 时可设置 `query`。

```json
{
  "name": "HTTP 朗读示例",
  "type": "http",
  "url": "https://example.com/v1/tts",
  "method": "POST",
  "body": {"text": "{text}", "language": "{lang}"},
  "format": "mp3",
  "timeout": 60
}
```

### OpenAI 兼容语音

程序在 `base_url` 后追加 `/audio/speech`。请按所用服务的文档填写 `model` 和 `voice`。

```json
{
  "name": "兼容语音示例",
  "type": "openai",
  "base_url": "https://example.com/v1",
  "api_key": "YOUR_API_KEY",
  "model": "YOUR_MODEL",
  "voice": "YOUR_VOICE",
  "format": "mp3",
  "speed": 1.0
}
```

## 存储和排错

- 配置保存在 `%APPDATA%\DaFeiYi\voices\<id>\voice.json`，里面可能有明文密钥和个人路径。不要直接分享整个目录。合成音频可能暂存于系统临时目录。
- 系统语音无声时，检查 Windows 是否已安装支持目标语言的语音。在线服务不可用时可切回系统语音。
- 本地服务连接失败时，先检查服务是否运行、端口是否一致。合成报错时，检查模型是否配套、参考音频是否仍在原处。
- Windows 播放报「文件名无效」时，检查临时目录是否过深。可以在单独的终端中临时指定一个较短且可写的 `TEMP` 和 `TMP` 路径再运行。
- 只使用有权使用的声线、权重和声音样本。不要上传他人录音或模仿他人身份。

[数据与隐私](PRIVACY.md) · [返回首页](../README.md)
