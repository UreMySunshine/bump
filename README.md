# Bump

基于 Textual 的终端工具管理界面。集中查看 Homebrew、npm 全局包和独立工具的版本，筛选并选择需要更新的项目。

## 功能

- Homebrew formula、cask 和依赖包清单（检查前同步 Homebrew 索引与第三方 tap）。
- 当前 npm 全局目录中的直接安装包清单。
- Bun、rustup、Rust、uv、OpenCode、Pi、Claude Code、Codex CLI、fx、Antigravity CLI（`agy`）、Cua Driver、Oh My Zsh 及自定义插件/主题、nvm、独立安装的 Starship 和全部通过 `uv tool` 安装的工具的版本检查。
- 深色、浅色、跟随终端三种主题，名称搜索、来源与状态筛选。
- 更新前确认，逐项显示等待、执行、下载、安装及成功或失败状态，保留本次会话的结果。

主要在 macOS 上验证。独立工具的不同安装渠道可能需要使用原包管理器升级；网络或版本查询失败会显示“未知”。

在 macOS 上，Bump 用 `agy --version` 读取本地版本，并按处理器架构查询 [Google 官方安装脚本](https://antigravity.google/cli/install.sh)使用的发布清单。确认更新后才执行 `agy update`。
Claude Code 原生安装默认查询官方发布源 `downloads.claude.ai/claude-code-releases/`（遵循 `~/.claude/settings.json` 中的 `autoUpdatesChannel`，默认 `latest`）；通过 npm 安装时查询 `@anthropic-ai/claude-code`。
Codex CLI 独立安装查询官方发布源 `releases.openai.com/codex/channels/latest`，确认更新后执行 `codex update`；若通过 Homebrew 或 npm 安装则交由对应包管理器检查与更新。
fx 通过 `fx --version` 读取本地版本，按 `fx config get update_channel` 选择的渠道查询 `releases.fx.sh`：stable 读取 `latest.txt`，dev 读取 `dev.json` 并比较提交前缀；确认更新后执行 `fx upgrade`。
Oh My Zsh 检查 `$ZSH`（默认 `~/.oh-my-zsh`）与对应远程分支的最新提交，确认更新后执行 `zsh "$ZSH/tools/upgrade.sh" -v minimal`；`$ZSH_CUSTOM/plugins/*` 与 `$ZSH_CUSTOM/themes/*` 下的 Git 仓库会单独检查跟踪分支并用 `git pull --ff-only` 更新。
nvm 检查 `$NVM_DIR`（默认 `~/.nvm`）的当前版本标签并与 GitHub 最新发布版本比较，确认更新后通过 `git fetch --tags` 与 `git checkout <tag>` 切换版本，不修改 shell 配置。
Starship 独立安装查询 GitHub 最新发布版本并通过官方安装脚本更新至原目录；若由 Homebrew 或 Cargo 安装则交由对应包管理器管理，不重复显示。
通过 `uv tool list` 识别所有当前 PATH 中由 uv 管理的工具（含 `browser-use`），查询 PyPI 最新版本并用 `uv tool upgrade`（或对固定版本执行 `uv tool install <pkg>==<新版本>`）更新。

## 浏览器与桌面自动化工具

| 工具 | 版本来源 | 确认后执行的更新命令 |
| --- | --- | --- |
| `cua-driver` | Cua Driver 当前选择的发布渠道 | `cua-driver update --apply` |
| `browser-use` | PyPI，仅识别当前 PATH 中由 uv 管理的安装 | `uv tool upgrade browser-use`。若安装时固定了版本，则用 `uv tool install browser-use==<新版本>` 更新固定版本。 |
| `chrome-devtools` / `chrome-devtools-mcp` | npm 全局包 `chrome-devtools-mcp` | `npm install -g chrome-devtools-mcp@latest` |
| `agent-desktop` | Homebrew 或 npm 全局包 | `brew upgrade agent-desktop` 或 `npm install -g --ignore-scripts agent-desktop@latest` |
| `agent-browser` | Homebrew 或 npm 全局包 | `brew upgrade agent-browser` 或 `npm install -g --ignore-scripts agent-browser@latest` |

Cua Driver 更新会跳过自动注册 MCP 和创建技能链接。更新沿用已配置的 HTTPS 代理，在 macOS 上也可使用系统代理设置。
当表中的 npm 工具与默认 npm 来自不同的 Node.js 安装目录时，Bump 优先使用与命令同目录且管理该包的 Node.js 和 npm。
Bump 更新 `agent-desktop` 和 `agent-browser` 的软件包，MCP 注册和技能安装由使用者单独管理。

## 安装与运行

推荐使用 Homebrew：

```sh
brew install uremysunshine/tap/bump
bump
```

Homebrew 使用独立的 Python 环境及固定版本依赖，首次运行无需下载 Textual。
升级使用 `brew update && brew upgrade uremysunshine/tap/bump`。

从源码运行需要 [uv](https://docs.astral.sh/uv/getting-started/installation/)：

```sh
git clone https://github.com/UreMySunshine/bump.git
cd bump
chmod +x bump
./bump
```

首次启动由 uv 创建隔离环境并安装 Textual 8.2.8，需要联网。也可以使用 Python 3.10+：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python bump
```

## 键盘操作

| 按键 | 操作 |
| --- | --- |
| j / k 或上下键 | 列表上下移动 |
| h / l 或左右键 | 列表横向滚动 |
| 空格 | 勾选或取消可更新项 |
| Enter | 为已勾选项目打开确认框 |
| Ctrl+A / Ctrl+N | 选择当前筛选结果中的可更新项 / 清空选择 |
| / | 聚焦搜索 |
| Ctrl+T | 循环切换深色、浅色、跟随终端 |
| Ctrl+R | 重新检查 |
| Ctrl+Q | 退出 |
| Escape | 关闭对话框 |

确认框默认聚焦“确认更新”，再次按 Enter 执行；Escape 或选择“取消”可退出。
更新列表左侧显示包名，右侧显示当前状态和命令最近输出。下载、安装阶段由命令输出识别；
命令未报告具体阶段时显示“正在执行”，阶段保持至下一次有效输出。已处理数量包含成功和失败项目。

## 主题设置

顶部主题按钮或 Ctrl+T 依次切换深色、浅色和跟随终端，并自动保存到
`$XDG_CONFIG_HOME/bump/preferences.json`（未设置时为 `~/.config/bump/preferences.json`）。
重启后恢复上次选择。配置损坏时使用深色；保存失败会显示提示。

“跟随终端”使用终端默认前景、背景及 ANSI 调色板，终端改变配色时随之变化；
它不检测 macOS 系统外观，也不在 Bump 自带深浅配色之间自动切换。

## 命令行检查与更新

```sh
./bump --check --no-color
./bump --json
./bump update
```

检查模式不升级软件。文本模式发现可更新项时退出码为 1，否则为 0；JSON 模式退出码为 0，调用方需检查结果中的 errors。
`bump update` 会自动检测并依次更新所有可更新项目（可搭配 `--no-color` 关闭彩色与动态刷新）；全部成功返回 0，出现检测错误或更新失败时返回 1。

## uv 独立安装凭据缺失

默认使用 `uv self update`。若已确认 uv 来自 Astral 官方独立安装脚本，但安装凭据缺失，可显式指定其路径：

```sh
BUMP_UV_STANDALONE_PATH="$HOME/.local/bin/uv" ./bump
```

仅在当前 uv 路径精确匹配且不是符号链接时启用：下载 Astral 官方安装脚本，使用原目录更新 uv/uvx，设置 `UV_NO_MODIFY_PATH=1`。仍需在界面确认后执行。通过 pip、Homebrew 等安装的 uv 不应使用此选项。

## 测试

```sh
uv run --with textual==8.2.8 python test_bump.py
```

测试模拟包清单和更新程序，不实际升级工具。

## 发布

修改 `bump` 中的 VERSION 并提交后，推送对应的 `vMAJOR.MINOR.PATCH` 标签。
Release 工作流运行测试，发布源码压缩包、依赖清单和 SHA256 校验文件。

[个人 tap](https://github.com/UreMySunshine/homebrew-tap) 每小时检查最新稳定版本，
通过 macOS 安装与运行测试后自动更新 formula；也可以手动触发 Publish formula。
GitHub 定时任务可能延迟，公开仓库长期无活动时会暂停定时运行。

更改依赖时，应同步更新 requirements.lock 和 homebrew-resources.json；
后者记录各固定版本纯 Python wheel 的 PyPI 下载地址和 SHA256。

## 许可证

[MIT](LICENSE)
