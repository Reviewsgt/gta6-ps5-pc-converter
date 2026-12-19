# GTA6 PS5 → PC 存档转换器

**下载：** [GitHub Releases](https://github.com/Reviewsgt/gta6-ps5-pc-converter/releases) · 当前版本 v1.1.0

一个 Windows 桌面小工具：选择**已经解密的 PS5 剧情存档**（JSAV 或 PS5 ASAV v1，单个文件/ZIP/文件夹），转换成 PC 模拟器（VODKA 等 Xbox 构建）可直接读取的 ASAV v2 存档，并写入目标 `7952987A\saves`。

预编译的 Windows 版本可从 GitHub Releases 下载；本仓库根目录就是源代码。

> 公开版不包含 `gta6_save_tool.py`。首次启动后点击界面上的“配置密钥组件…”，
> 让程序从原项目下载该文件（或选择你自己已有的文件）。程序校验 SHA-256 后把它保存到当前用户的 AppData。

## 功能

- 输入：
  - `SARC0000`–`SARC0015` 的 JSAV / PS5 ASAV v1 文件；
  - 或多个存档的 ZIP/文件夹（批量）。
- JSAV 不自带标题/时间时：
  - 自动尝试从正在运行的 EFG 本地页读取当前显示的标题与保存时间；
  - 也可以手动填写。
- 目标：
  - 自动查找常见 PC 模拟器数据目录（优先最近使用过的），可手动选 `7952987A`；
  - 作为新版本写入（保留旧版本、Player、设置），或新建槽位；
  - 写入前备份整个 `saves` 目录，检测到游戏运行时拒绝写入。
- 校验：
  - 写入前对转换结果做 ASAV 解码回读，确认 JSAV 与源文件一致；
  - 槽位的 `0`、`1`、`manifest` 按 Xbox/PC 存档规则生成。

## 使用

直接运行 `GTA6-PS5-PC-Converter.exe`，按界面提示操作；详细说明见同目录的 [使用说明.txt](使用说明.txt)。

如果要用其他模拟器：选择该模拟器的数据目录（内含 `7952987A`）即可；VODKA 的默认自动检测会优先找 `VodkaData`。

## 局限

- 不负责解密 PS5 外层 `sdimg_*` 加密镜像；必须先用 PS5 存档工具/EFG 导出解密文件。
- 暂不支持 `memory.dat` 自动存档、Player 资料转换。
- 需要目标里已有至少一个剧情存档作为格式模板；游戏构建差异通过 section 数量警告提示，但不能保证跨版本都兼容。
- 非官方工具；修改存档有风险，请使用备份。
- 需要的 `gta6_save_tool.py` 由用户从原作者仓库获取，本程序和公开仓库不分发该文件。
  原作者仓库未声明明确许可证；请遵守其条款。详见 [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)。

## 从源码构建

需要 Windows、Python 3.13 x64（含 tkinter）。在仓库根目录执行：

```powershell
pip install -r requirements.txt
.\build.bat
```

也可以直接运行 PyInstaller；PowerShell 如果因执行策略拦截 `build.ps1`，用
`powershell -ExecutionPolicy Bypass -File .\build.ps1` 或直接双击 `build.bat`。

或：

```powershell
python -m PyInstaller --noconfirm --clean --onefile --windowed `
  --name GTA6-PS5-PC-Converter --icon assets\app.ico `
  --add-data "assets\app.ico;assets" `
  --collect-all cryptography app.py
```

生成文件在 `dist\GTA6-PS5-PC-Converter.exe`。

## 文件结构

- `app.py`：Tkinter GUI 与命令行检查模式
- `core.py`：输入解析、目标检测、ASAV 构建、槽位写入、备份
- `assets\`：应用图标
- `使用说明.txt`：面向使用者的操作说明
- `THIRD_PARTY_NOTICES.txt`：第三方声明
- `LICENSE`：本程序的 MIT 许可证

## 授权与致谢

见 [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)。感谢 alfizari、Noamb15、spk-c、NotHGM 及社区公开的存档格式资料。
