# 发布大肥译 v0.5.0

## 首次发布

1. **确认仓库名称。** 默认地址是 `https://github.com/yanggengbo/DaFeiYi`。如果使用其他地址，先把 `README.md`、`AGENTS.md`、`docs/AI_INSTALL.md` 和 `scripts/setup.ps1` 中的账号与仓库名一并替换，并同步这份说明。安装器会从这个仓库查找正式版。
2. **提交源码。** 把包含 `install.bat` 的目录作为仓库根目录，核对下方文件清单，再提交到 GitHub 的公开仓库。打开主页应能直接看到 `install.bat` 和 `README.md`。这一步完成后，用户已可将仓库链接交给 [本机 AI 助手](AI_INSTALL.md) 从源码安装。
3. **推荐另发 Windows 成品。** 核对 [第三方组件与再分发说明](../THIRD_PARTY_NOTICES.md)，尤其是二进制依赖与模型的随包材料。在 [GitHub Releases](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository) 新建正式发布，选择对应源码提交，标签填 `v0.5.0`。上传下表两份附件，保留文件名。发布为最新正式版，避免选成预发布或仅保存草稿。不要把附件提交到源码仓库。
4. **验收链接。** 在独立 Windows 环境里，只给有本机操作权限的 AI 助手 [首页](../README.md) 的一句话。检查安装输出为 `v0.5.0 [Binary]`（有正式包）或 `v0.5.0 [Source]`（仅源码），检查托盘、桌面和开始菜单的图标，并用示例句试译。退出后验证更新、卸载及资料保留。

| Release 附件 | 用途 |
| --- | --- |
| `DaFeiYi-v0.5.0-windows-x64.zip` | 包含 EXE、运行环境、默认 OCR 模型、图标和许可文件。保持目录结构完整 |
| `DaFeiYi-v0.5.0-windows-x64.zip.sha256` | 与上方 ZIP 配套的 SHA-256 摘要。重新构建时两份文件一起更新 |

安装器查询 [最新正式版](https://docs.github.com/en/rest/releases/releases#get-the-latest-release)，按标签拼出文件名，优先使用 GitHub 返回的 SHA-256 摘要，也能读取配套校验文件。摘要不匹配会停止安装。后续发布请递增 `app/__init__.py` 里的版本号，同步首页、更新记录和标签，再按 [开发指南](DEVELOPMENT.md) 重新构建。已安装的同版本成品在更新时只做自检。

## v0.5.0 公开范围

| 项目 | 当前处理 |
| --- | --- |
| 软件名称 | 大肥译（DaFeiYi），Windows 桌面翻译工具 |
| 仓库说明建议 | Windows 桌面翻译工具，支持截图、划词、连续阅读、语音朗读和直播字幕。免费公开源码，仅限个人非商业使用。 |
| 仓库主题建议 | `windows`、`translation`、`ocr`、`subtitles`、`pyside6`、`faster-whisper` |
| 许可 | 保留 [原项目许可](../LICENSE)，禁止未经授权的商用。请勿添加另一套开源许可证或使用标准开源许可徽章 |
| 资源 | 提交运行所需的应用图标、「大肥鱼」精灵与配置、经过检查的演示截图。保留自定义形象和声线包说明 |
| 模型 | 三个默认 OCR 模型从已安装的依赖包复制。语音识别权重按需下载。均不提交到 Git |
| 发布形式 | 源码和 Windows 成品分开发布，构建流程见 [开发指南](DEVELOPMENT.md) |
| 已知问题 | [DeepL 鉴权和 DeepSeek 模型配置](ENGINES.md) 已列入说明。在线接口可用性需要单独验证 |

## 发布前核对

- [ ] 比对 `app/__init__.py` 的版本、首页和 [更新记录](../CHANGELOG.md)。公开标签建议为 `v0.5.0`。
- [ ] 从干净的源码目录重建环境，依次准备模型、运行自检和单元测试。确认 [验证记录](VERIFICATION.md) 的适用范围。
- [ ] 检查暂存清单。根目录应直接包含 `README.md`、`LICENSE`、`AGENTS.md`、`install.bat`、`update.bat`、`uninstall.bat`、`run.py`、`run.bat`、依赖清单、`pytest.ini`、`.gitignore`、`.gitattributes`，以及 `app/`、`docs/`、`scripts/`、`tests/`、`licenses/`、`.github/`。
- [ ] 确认不含虚拟环境、缓存、构建目录、旧版本 EXE、自动生成的 `.spec`、模型、录音、真实配置、凭据、桌面截图、历史数据库或日志。
- [ ] 检查所有示例均为虚构或获准公开的内容。确认 [第三方说明与勘误](../THIRD_PARTY_NOTICES.md) 和 [隐私说明](PRIVACY.md) 与本版一致。
- [ ] 确认 Git 提交署名和邮箱适合公开。首次发布至新仓库时，确认仓库所有者、名称和可见性为预期值。

### 首次提交前在本机预览

仅在准备作为仓库根目录的文件夹运行。若已有 Git 仓库，跳过初始化。下列命令用于检查文件清单，不会上传。

```powershell
git init -b main
git add --dry-run .
git status --short --untracked-files=all
```

建议用 Git 一次提交完整目录。新建远程仓库时可选择空仓库，使用源码里现有的 README、LICENSE 和忽略规则。请参阅 [GitHub 导入本地项目指南](https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github)。

如使用网页上传，[GitHub 的单次文件数上限为 100](https://docs.github.com/en/repositories/working-with-files/managing-files/adding-a-file-to-a-repository)。本版共 141 个文件。可先上传 `app/`（53 个文件），再上传其余目录和根文件（88 个文件）。两批都从仓库根目录操作，核对点号开头的文件是否齐全。直接拖入文件时要自行检查内容，避免带入运行后生成的文件。

### 可选的后续工作

- 如果需要接受商业授权咨询，可在项目主页补充专用公开联系渠道。当前使用原许可中的联系说明。
- 维护 DeepL 接口或更新默认模型时，在独立变更中补充测试并更新兼容性说明。
