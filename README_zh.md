# gswap

**语言 / Language**: [简体中文](README_zh.md) | [English](README.md)

Google 多账号交互式切换器、隔离执行器与实时额度/算力看板，一套工具统一纳管四大 Google CLI 服务：

- **Google Antigravity CLI (`agy`)** — `ccswap` 风格交互菜单与免重登秒切账号、Token 文件 `0400` 只读权限保护（防止后台旧终端面板原地覆写刚切换的账号）、系统 Keyring 同步（Linux `secret-tool` / macOS `security` 钥匙串），以及 5 小时窗口与周限模型额度实时查询。
- **Google Colab (`colab-cli`)** — 多账号独立 ADC 凭据与会话状态隔离、实时查询 Compute Units (CU) 算力余额 / 消耗速率 / 活跃 GPU 会话，以及多账号训练池注册表导出。
- **Google Drive (`rclone`)** — 多账号远端自动映射，支持 `:path` 简写自动展开为对应账号的 `<remote>:path`。
- **Google Cloud SDK (`gcloud`)** — 多账号命名配置隔离、默认 Project 自动注入，以及全局默认 `active_config` 一键切换。
- **中英双语界面 (`zh` / `en`)** — 原生支持简体中文与英文（支持根据系统环境变量自动识别、也可在菜单「更多功能」里切换）。

零第三方 Python 依赖（仅使用 Python 3.10+ 标准库）。

---

## 安装步骤

### 方式一：直接软链（推荐）

```bash
git clone https://github.com/L1meSn0w/gswap.git
cd gswap
chmod +x gswap.py
mkdir -p ~/.local/bin
ln -sf "$(pwd)/gswap.py" ~/.local/bin/gswap
```

### 方式二：使用 `pipx` 或 `uv tool`

```bash
uv tool install git+https://github.com/L1meSn0w/gswap.git
```

---

## 快速上手与使用步骤

### 1. 交互式菜单（直接输入 `gswap`）

在终端直接输入 `gswap`，日常功能都在菜单里。用 **`↑` / `↓`（或 `j` / `k`）+ 回车** 选择，也可直接按快捷键：

```text
╭──────────────────────────────────────────────────────────────────────────╮
│  gswap — Google 多账号管理中心 (AGY · Colab · Drive · GCloud)            │
╰──────────────────────────────────────────────────────────────────────────╯

请选择: (↑/↓ 选择, Enter 确认, 或直接按快捷键, q 退出)
 ❯ [a] 🤖 切到推荐账号（按额度）
   [1] 🔀 切到 alice@example.com  ← 当前
   [2] 🔀 切到 bob@example.com
   [u] 📊 查看额度
   [n] ➕ 添加 / 登录账号
   [m] ⚙️  更多功能
   [q] 退出
```

**更多功能**里有：切换 GCloud 默认账号、Colab 算力与 GPU 会话、移除 AGY 账号、导出训练池配置、切换界面语言。

推荐账号由 `quota_recommend.py` 计算：先用 24 小时内就要重置的额度，再用剩余 ≥30% 的账号，最后一段按距重置的时间均匀使用。

---

### 2. 供脚本调用的命令

```bash
gswap status [acct] [--json]              # 账号与已绑定服务，不查额度
gswap quota [acct] [--json]               # 附带实时 Colab CU 与 AGY 5h/周限额度
gswap best [--json]                       # 切到推荐的 AGY 账号
gswap auto [--dry-run] [--json]           # 同上，但有后台 agy 任务时跳过（适合定时器）
gswap use <acct> [all|agy|gcloud]         # 切换默认账号

# 以指定账号运行服务（账号 ID、序号或邮箱前缀）
gswap second colab sessions
gswap 1 usage
gswap default drive lsd :
gswap default gcloud compute instances list

gswap login <acct> agy|colab|drive|gcloud # 授权绑定服务
gswap sync-trainpool                      # 导出 Colab 训练池注册表
```

**从 0.3 升级：** `next`、`sw`、`switch`、`menu`、`list`、`add`、`remove`、`lang` 已删除，请改用菜单；临时指定语言用 `--lang zh|en`。

---

## 配置文件说明

- **统一账号注册表 (`~/.config/google-accounts/accounts.json`)** — 仅记录账号元信息与各服务的配置/凭据路径（**绝不直接存放** OAuth Token 或密钥正文），并自动合并 Antigravity 凭据金库中的账号槽位。
- **可选全局与本机路径配置 (`~/.config/google-accounts/settings.json`)** — 可配置界面语言（`"lang": "zh"` 或 `"en"`），或自定义二进制路径（`colab_bin`、`rclone_bin`、`gcloud_bin`、`python_bin`）与目录路径（`gcloud_dir`、`rclone_conf`、`colab_secrets_dir`、`colab_sessions_dir`、`train_pool_registry`）。
- **Antigravity 凭据金库 (`~/.local/share/gswap/`)** — 以 `0600` 权限存放各槽位 OAuth 凭据（`sequence.json` 与 `credentials/.agy-credentials-<slot>-<email>.json`）。

---

## 运行单元测试

```bash
python3 -m unittest discover -s tests -v
```

## 开源协议 (License)

MIT
