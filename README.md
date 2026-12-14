<p align="center">
  <img src="packaging/card-pi-store.png" width="88" alt="Card Pi">
</p>
<h1 align="center">Card Pi</h1>
<p align="center">在 CardputerZero 上使用 Pi 编程助手，在小屏上继续终端会话。</p>
<p align="center">
  <a href="https://github.com/Moeyuuko/Card-Pi/releases/latest"><img src="https://img.shields.io/github/v/release/Moeyuuko/Card-Pi?color=39768f" alt="最新版本"></a>
  <img src="https://img.shields.io/badge/Linux-ARM64-39768f" alt="Linux ARM64">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-428564" alt="MIT 许可证"></a>
</p>
<p align="center">
  <a href="https://github.com/Moeyuuko/Card-Pi/releases/latest">下载最新版</a> ·
  <a href="docs/guide.md">使用手册</a> ·
  <a href="https://github.com/Moeyuuko/Card-Pi/issues">反馈问题</a> ·
  <a href="README_EN.md">English</a>
</p>

Card Pi 是为 CardputerZero 的 320 × 170 屏幕和实体键盘设计的第三方 [Pi](https://pi.dev/) 客户端，提供简体中文和英文界面。

Card Pi 直接调用设备上的 Pi。在同一设备账号下，它与终端共用模型登录、配置、项目扩展和会话。你可以在 SSH 或 ZeroDesk 中开始一项任务，稍后在设备上打开同一项目，继续之前的对话。

## 界面预览

| 首页 | Markdown 对话 |
| --- | --- |
| ![首页的项目与会话入口](docs/images/home.png) | ![对话中的标题和测试用例列表](docs/images/chat.png) |
| **中文输入** | **显示设置** |
| ![Rime 拼音候选栏](docs/images/pinyin.png) | ![状态栏和列表显示选项](docs/images/display.png) |

使用示例数据在本地渲染，原始分辨率为 320 × 170。

## 功能特性

- **项目与会话**　浏览本地目录、设置默认项目或继续上次会话。会话可以重命名，移入回收站后也可以恢复。
- **对话与工具**　流式阅读 Markdown 回复，在全屏历史中展开命令摘要，查看完整命令、执行状态和输出。
- **模型与命令**　切换模型和思考等级，选择技能或提示词模板，也可进入 Pi 原生终端登录或调整设置。
- **离线中文输入**　内置 Rime 拼音输入，支持全拼、自然码双拼、简繁切换和词频学习。
- **小屏显示**　自定义字号、行距、字体渲染和打字机效果，在状态栏查看上下文用量、Token 消耗和费用。

## 安装与使用

从 [GitHub Releases](https://github.com/Moeyuuko/Card-Pi/releases/latest) 下载 ARM64 的 `.deb` 文件，复制到 CardputerZero。在只包含一个匹配版本的目录中运行以下命令安装或升级。

```sh
sudo apt install ./card-pi_*_arm64.deb
```

1. 从设备主屏幕打开 **Card Pi**。客户端会查找本机的 Pi。若已安装但未被识别，可手动指定可执行文件路径。
2. **安装包不包含 Pi 核心。** 首次使用 Pi 时，选择「安装」运行官方安装器，再从「设置 → Pi 设置 → 登录服务商」完成登录。已有登录可直接复用。
3. 选择项目目录，新建会话或恢复已有会话。

按键操作、拼音输入和会话管理见[使用手册](docs/guide.md)。模型和服务商配置见 [Pi 配置文档](https://docs.pi.dev/latest/configuration)。

## 从源码构建

在仓库根目录运行以下命令。构建脚本仅使用 Python 标准库，生成的 ARM64 Debian 安装包位于 `dist/`。

```sh
python3 packaging/build_deb.py
```

## 致谢与许可

感谢 [Pi](https://github.com/earendil-works/pi) 提供编程助手、RPC 接口和原生终端界面，感谢 [Rime](https://rime.im/) 及[拼音](https://github.com/rime/rime-pinyin-simp)、[朙月拼音](https://github.com/rime/rime-luna-pinyin)和[双拼](https://github.com/rime/rime-double-pinyin)方案维护者提供中文输入支持。

感谢 M5Stack、[CardputerZero 社区](https://github.com/CardputerZero)和 [Card HY2](https://github.com/Moeyuuko/card-hy2) 提供设备接入参考，以及 [Pillow](https://github.com/python-pillow/Pillow)、[pyte](https://github.com/selectel/pyte) 和字体维护者提供渲染与终端支持。

Card Pi 由独立开发者维护，自有代码采用 [MIT 许可证](LICENSE)。第三方组件遵循各自的许可证。
