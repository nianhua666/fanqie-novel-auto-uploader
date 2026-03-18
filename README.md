# 番茄小说自动上传

原项目名：番茄作家助手章节上传器（低并发 GUI 版）

这是一个用于 **授权场景** 的桌面工具，目标是：

1. 清洗 TXT 小说格式（修复每两行多出的空行）。
2. 自动按章节顺序上传到番茄作家助手页面。
3. 严格单线程、低速、可配置延时，降低触发风控概率。
4. 支持断点续传、失败重试、日志追踪。

## 项目信息

- 项目名称：番茄小说自动上传
- 作者：年华
- 当前版本：0.2.0
- 开源协议：MIT（见 `LICENSE`）
- GitHub 仓库：https://github.com/nianhua666/fanqie-novel-auto-uploader

## 主要功能

- 文本清洗：去除多余空行、统一换行、去除行尾空格。
- 章节解析：按“第XXX章”自动拆章。
- 上传执行：严格顺序上传，不做并发请求。
- 发布流程自动化：支持“下一步 -> 发布提示 -> 风险检测 -> 发布设置 -> 确认发布”链路。
- 页面跳转适配：发布后若自动回到章节管理页，会自动点击“新建章节”并切换到新打开页面继续上传。
- 防风控节流：每章随机延时、动作间隔、可配置重试。
- 进度同步：状态文件记录已成功章节，支持从第 N 章继续。
- 管理页校验：在章节管理页会读取“第XX章”并同步本地进度，节流等待期间也会执行一次校验，避免重复上传。
- 日历统计：GUI 提供“每日上传字数日历”，可查看每日已上传字数、剩余字数与定时槽位。
- 图形化界面：文件选择、参数设置、章节预览、实时日志。
- 界面优化：基础配置/上传策略/高级选择器三标签页，避免单屏过长。
- 高级选择器：按“编辑控件/发布流程/AI与定时/提示词”折叠分组。
- 账号管理：支持多账号 Edge 用户目录保存与一键切换。
- 登录控制：支持“账号登录窗口”与“自动检查登录状态”。
- 章节看板：每章实时显示上传进度、状态、结果详情和更新时间。
- 登录等待：若未登录，会保持 Edge 窗口并持续等待手动登录后自动继续。
- 日限兜底：按“日期 -> 剩余字数”持久化配额，若当天不足自动排到次日；若次日不足继续顺延到下一天。
- 连续排队：一旦已进入定时队列，后续章节不会回退到更早日期，确保排队日期连续。
- 定时核验：定时发布日期和时间写入后会按 `YYYY-MM-DD` 与 `HH:MM` 进行读回核验。
- 定时确认：日期输入后会自动点击日历中高亮日期，时间输入后会自动点击时间面板“确定”。
- 选择重试：日期/时间选择失败时优先在当前发布设置内重试，不会立即回退到整章重提交流程。
- 自修复日志：日期/时间控件异常会写入 `autofix.log`（位于进度文件同目录），用于后续自动优化与排障。
- 内存控制：累计新开 3 个标签页后，自动关闭最新页之前的旧页面。

## 环境要求

- Windows 10/11
- Python 3.10+
- Microsoft Edge（已安装）

## 安装

```powershell
cd c:\Users\年华\.ssh\fanqie_uploader
powershell -ExecutionPolicy Bypass -File setup_env.ps1
```

## 启动

```powershell
cd c:\Users\年华\.ssh\fanqie_uploader
powershell -ExecutionPolicy Bypass -File run_app.ps1
```

也可以直接使用：

```powershell
cd c:\Users\年华\.ssh\fanqie_uploader
.\.venv\Scripts\python app.py
```

## 打包 EXE

目录版（更稳定）：

```powershell
cd c:\Users\年华\.ssh\fanqie_uploader
powershell -ExecutionPolicy Bypass -File build_exe.ps1
```

单文件版（体积更大，启动更慢）：

```powershell
cd c:\Users\年华\.ssh\fanqie_uploader
powershell -ExecutionPolicy Bypass -File build_exe.ps1 -OneFile
```

输出目录：

- onedir: `.\dist\FanqieUploader\FanqieUploader.exe`
- onefile: `.\dist\FanqieUploader.exe`

## 构建安装包（Inno Setup）

先安装 Inno Setup 6（包含 `ISCC.exe`），然后执行：

```powershell
cd c:\Users\年华\.ssh\fanqie_uploader
powershell -ExecutionPolicy Bypass -File build_installer.ps1
```

输出目录：

- `.\dist\installer\FanqieUploader-setup-<version>.exe`

## 持续自动循环打磨

示例：连续 5 轮执行“编译 + 单测 + EXE + 安装包”

```powershell
cd c:\Users\年华\.ssh\fanqie_uploader
powershell -ExecutionPolicy Bypass -File continuous_polish.ps1 -LoopCount 5 -BuildExe -BuildInstaller
```

不设置 `-LoopCount` 时会持续循环，按 `Ctrl + C` 停止。

## 一键全自动验收（无需人工参与）

该命令会自动执行：编译、单测、EXE 构建、安装包构建、静默安装、安装后启动冒烟测试。

```powershell
cd c:\Users\年华\.ssh\fanqie_uploader
powershell -ExecutionPolicy Bypass -File verify_release.ps1 -Version 0.2.0
```

## 首次使用建议

1. 在“基础配置”页填入发布页面 URL，并设置小说路径。
2. 在“账号与登录”区域输入账号名后点击“添加账号”，系统会保存一个独立 Edge 用户目录。
3. 点击“检查登录状态”可自动检测当前账号是否已登录作家后台。
4. 若未登录，点击“账号登录”，在弹出的浏览器里完成登录；结束后点“结束登录窗口”。
5. 在“上传策略”页设置起始章节和等待时间（字数配额由日历自动管理，默认 50000/天）。
6. 点击“清洗并解析”确认章节数量和标题。
7. 点击“自动校准选择器”生成模板。
8. 点击“开始上传”执行正式上传。

## 登录持久化说明

- 源码运行时：数据默认保存在项目目录 `.runtime/`。
- EXE 运行时：数据默认保存在 `%LOCALAPPDATA%\FanqieUploader\`。
- Edge 登录态依赖 `edge-profile` 目录，请保持同一账号使用同一用户目录。
- 若你手动改了“Edge 用户目录”，下次需要继续使用同一路径才能保留登录态。

## 低并发策略说明

- 仅单线程顺序上传。
- 每章发布后随机等待 `min_delay_sec ~ max_delay_sec` 秒。
- 单章失败只做有限次重试（可配置）。
- 所有请求串行，不会批量并发提交。

## 上传逻辑说明（番茄页面适配）

- 支持两种入口：
  - 直接使用 `publish_url` 进入创建章节页面。
  - 启用导航工作流后，从作者后台进入作品管理并点击创建章节。
- 可启用“强制从创建章节进入编辑页”，避免使用历史章节直链导致进入错误页面。
- 进入编辑页后默认等待 5 秒检测“已编辑/草稿”类提示；若命中会自动点击取消并清空平台自动填入内容，再重新填入目标章节。
- 自动填写章节序号、标题、正文。
- 自动点击右上角“下一步”。
- 若出现“发布提示（错别字未修改）”弹窗，会自动点击“提交/确定提交”继续流程。
- 若发布后跳转到 `chapter-manage` 页面，自动点击“新建章节”（支持新标签页自动切换）。
- 新开页累计到 3 次后会自动清理旧标签页，仅保留最新页面以降低内存占用。
- 若出现“发布提示”，自动点击“继续”。
- 若出现“是否进行内容风险检测”，自动点击“确定”。
- 进入“发布设置”后，默认尝试设置“是否使用AI=否”。
- 当字数超出当天剩余额度时，自动开启定时发布；若次日额度仍不足，会自动延后到有剩余额度的日期。
- 定时日期/时间设置后会执行读回核验，不一致时重试并报错终止，避免错误定时。
- 成功与失败均依据页面提示词判定，可在 GUI 中修改。
- “手动起始章优先”开启时，会严格从你输入的章节号开始上传。
- 章节列表支持双击“序号”打开章节内容预览窗口。

## 真实页面选择器校准模板

- GUI 的“自动校准选择器”会基于当前账号发布页抓取可编辑控件和按钮。
- 校准结果会自动回填到 GUI 输入框并保存。
- 同时生成模板文件：`.runtime/selector_template.fanqie.json`。
- 页面结构变动后，可再次执行校准快速适配。

## 目录结构

```text
fanqie_uploader/
  app.py
  requirements.txt
  fanqie_uploader/
    models.py
    config_store.py
    text_cleaner.py
    chapter_parser.py
    progress_store.py
    browser_session.py
    uploader_engine.py
    gui/
      styles.py
      main_window.py
  tests/
```

## 免责声明

请仅在你拥有合法权限和授权的账号、作品上使用。
