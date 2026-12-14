<p align="center">
  <img src="packaging/card-pi-store.png" width="88" alt="Card Pi">
</p>
<h1 align="center">Card Pi</h1>
<p align="center">Pick up a Pi coding session on your CardputerZero, right where you left off in the terminal.</p>
<p align="center">
  <a href="https://github.com/Moeyuuko/Card-Pi/releases/latest"><img src="https://img.shields.io/github/v/release/Moeyuuko/Card-Pi?color=39768f" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/Linux-ARM64-39768f" alt="Linux ARM64">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-428564" alt="MIT license"></a>
</p>
<p align="center">
  <a href="https://github.com/Moeyuuko/Card-Pi/releases/latest">Download</a> ·
  <a href="docs/guide.md">User guide (Chinese)</a> ·
  <a href="https://github.com/Moeyuuko/Card-Pi/issues">Report an issue</a> ·
  <a href="README.md">简体中文</a>
</p>

Card Pi is a third-party [Pi](https://pi.dev/) client designed for the CardputerZero’s 320 × 170 display and physical keyboard. The interface is available in English and Simplified Chinese.

Card Pi runs the Pi CLI on your device. Under the same device account, it shares provider credentials, configuration, project extensions and sessions with the terminal. Start a task over SSH or in ZeroDesk, then open the same project on the device to continue the conversation.

## Screenshots

| Home | Markdown chat |
| --- | --- |
| ![Project and session shortcuts](docs/images/home-en.png) | ![A heading and a list of test cases in chat](docs/images/chat-en.png) |
| **Chinese input** | **Display settings** |
| ![Rime Pinyin candidates](docs/images/pinyin-en.png) | ![Header and list preferences](docs/images/display-en.png) |

Rendered locally at the native 320 × 170 resolution using sample data.

## Features

- **Projects and sessions** — Browse local folders, set a default project or resume your last session. Rename sessions and recover them from the trash.
- **Chat and tools** — Read streaming Markdown replies. Expand a command summary in full-screen history to see the command, status and output.
- **Models and commands** — Switch models and thinking levels, choose skills and prompt templates, or open Pi’s native terminal to sign in and change settings.
- **Offline Chinese input** — Type with Rime using full Pinyin or Ziranma double Pinyin, switch between Simplified and Traditional Chinese, and let Rime learn your vocabulary.
- **Display options** — Adjust font size, line spacing, font smoothing and typing effects. Check context usage, token counts and cost in the status bar.

## Installation and setup

Download the ARM64 `.deb` from [GitHub Releases](https://github.com/Moeyuuko/Card-Pi/releases/latest) and copy it to your CardputerZero. In a directory containing only one matching package, run the following command to install or upgrade.

```sh
sudo apt install ./card-pi_*_arm64.deb
```

1. Open **Card Pi** from the device home screen. If the app cannot find an existing Pi installation, select the executable manually.
2. **The package does not include the Pi CLI.** If you are new to Pi, choose **Install** to run the official installer, then sign in to a provider under **Settings → Pi settings**. Existing sign-ins carry over.
3. Choose a project folder and start a new session or resume an existing one.

See the [user guide (Chinese)](docs/guide.md) for controls, Pinyin input and session management. For model and provider setup, see the [Pi configuration guide](https://docs.pi.dev/latest/configuration).

## Build from source

Run the following command from the repository root. The build script uses only the Python standard library and writes the ARM64 Debian package to `dist/`.

```sh
python3 packaging/build_deb.py
```

## Credits and license

Thanks to [Pi](https://github.com/earendil-works/pi) for the coding agent, RPC interface and native terminal UI, and to [Rime](https://rime.im/) and the maintainers of [Pinyin](https://github.com/rime/rime-pinyin-simp), [Luna Pinyin](https://github.com/rime/rime-luna-pinyin) and [Double Pinyin](https://github.com/rime/rime-double-pinyin) for Chinese input support.

Thanks also to M5Stack, the [CardputerZero community](https://github.com/CardputerZero) and [Card HY2](https://github.com/Moeyuuko/card-hy2) for device integration examples, and to the maintainers of [Pillow](https://github.com/python-pillow/Pillow), [pyte](https://github.com/selectel/pyte) and the fonts used by Card Pi.

Card Pi is independently maintained and released under the [MIT license](LICENSE). Third-party components retain their own licenses.
