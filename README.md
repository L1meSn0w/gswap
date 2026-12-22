# gswap

**Language / 语言**: [English](README.md) | [简体中文](README_zh.md)

Interactive multi-account switcher, isolated service runner, and real-time quota/compute center for Google CLI tools:

- **Google Antigravity CLI (`agy`)** — `ccswap`-style interactive menu & instant account switching without relogin, `0400` read-only token file protection (prevents background TUI panels from overwriting your switched token in-place), OS keyring sync (Linux `secret-tool` / macOS `security` Keychain), and live 5-hour & weekly model quota inspection.
- **Google Colab (`colab-cli`)** — per-account ADC credentials, isolated session state files, real-time Compute Units (CU) balance / burn rate / active GPU session inspection, and multi-account training pool registry export.
- **Google Drive (`rclone`)** — per-account remote mapping with `:path` shorthand expansion (`:datasets` $\rightarrow$ `<remote>:datasets`).
- **Google Cloud SDK (`gcloud`)** — per-account named configurations, default project routing, and global active configuration switching.
- **Bilingual UI (`zh` / `en`)** — supports both English and Simplified Chinese out of the box (auto-detected from locale, togglable inside the interactive menu under More → Language).

Zero third-party Python dependencies (Python 3.10+ standard library only).

---

## Installation

### Option 1: Direct Symlink (Recommended)

```bash
git clone https://github.com/L1meSn0w/gswap.git
cd gswap
chmod +x gswap.py
mkdir -p ~/.local/bin
ln -sf "$(pwd)/gswap.py" ~/.local/bin/gswap
```

### Option 2: `pipx` or `uv tool`

```bash
uv tool install git+https://github.com/L1meSn0w/gswap.git
```

---

## Quick Start & Usage

### 1. Interactive Menu (`gswap`)

Run `gswap` in your terminal. Everything a person needs is in the menu. Navigate with **`↑` / `↓` (or `j` / `k`) + `Enter`**, or press a shortcut key:

```text
╭──────────────────────────────────────────────────────────────────────────╮
│  gswap — Google Multi-Account Center (AGY · Colab · Drive · GCloud)      │
╰──────────────────────────────────────────────────────────────────────────╯

Select: (↑/↓ to move, Enter to confirm, or press shortcut key, q to quit)
 ❯ [a] 🤖 Switch to the recommended account (by quota)
   [1] 🔀 Use alice@example.com  ← current
   [2] 🔀 Use bob@example.com
   [u] 📊 Quotas
   [n] ➕ Add / login account
   [m] ⚙️  More
   [q] Quit
```

**More** holds the default GCloud account, Colab compute and GPU sessions, removing an AGY account, the train-pool export, and the display language.

The recommended account comes from `quota_recommend.py`: use quota that resets within 24 hours first, then accounts with at least 30% left, then spread the remainder until reset.

---

### 2. Commands for Scripts

```bash
gswap status [acct] [--json]              # accounts and wired services, no quota queries
gswap quota [acct] [--json]               # plus live Colab CU and AGY 5h/weekly quotas
gswap best [--json]                       # switch agy to the recommended account
gswap auto [--dry-run] [--json]           # same, but skips while background agy work runs (for timers)
gswap use <acct> [all|agy|gcloud]         # switch the default account

# Run a service as an account (ID, 1-based number, or email prefix)
gswap second colab sessions
gswap 1 usage
gswap default drive lsd :
gswap default gcloud compute instances list

gswap login <acct> agy|colab|drive|gcloud # authorize a service
gswap sync-trainpool                      # export the Colab train-pool registry
```

**Upgrading from 0.3:** `next`, `sw`, `switch`, `menu`, `list`, `add`, `remove` and `lang` were removed; use the menu instead. For a one-off language, pass `--lang en|zh`.

---

## Configuration

- **Account Registry (`~/.config/google-accounts/accounts.json`)** — Stores account metadata and file paths only (**never** raw OAuth tokens or secrets). Automatically merges accounts imported into the Antigravity vault.
- **Optional Settings (`~/.config/google-accounts/settings.json`)** — Configure display language (`"lang": "en"` or `"zh"`), override binary paths (`colab_bin`, `rclone_bin`, `gcloud_bin`, `python_bin`), or customize config directories (`gcloud_dir`, `rclone_conf`, `colab_secrets_dir`, `colab_sessions_dir`, `train_pool_registry`).
- **Antigravity Credential Vault (`~/.local/share/gswap/`)** — Stores per-slot OAuth credentials with `0600` permissions (`sequence.json` and `credentials/.agy-credentials-<slot>-<email>.json`).

---

## Running Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT
