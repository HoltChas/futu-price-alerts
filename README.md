# Futu Price Alerts / 富途价格提醒批量工具

Batch create and manage Futu / moomoo price alerts through FutuOpenD.

通过本机 FutuOpenD 批量创建、查询、更新和删除富途 / moomoo 到价提醒。

This tool is intentionally narrow:

这个工具的边界非常窄：

- Creates price alerts only.
- 只创建价格提醒。
- Uses quote APIs only.
- 只使用行情接口。
- Does not initialize trade contexts.
- 不初始化交易上下文。
- Does not call `unlock_trade`.
- 不调用 `unlock_trade`。
- Does not call `place_order`.
- 不调用 `place_order`。
- Does not read broker positions.
- 不读取券商账户持仓。
- Does not auto-buy or auto-sell.
- 不自动买入或卖出。

It is not affiliated with Futu, Futunn, moomoo, or Nasdaq TotalView. Final investment decisions remain manual.

本项目与富途、Futunn、moomoo 或 Nasdaq TotalView 无关联。提醒触发后，最终操作仍由用户手动决定。

## Features / 功能

- Validate alert YAML before touching FutuOpenD.
- 创建前校验 YAML 配置。
- Dry-run planned alerts.
- 支持 dry-run 预览。
- Batch create alerts through `OpenQuoteContext`.
- 通过 `OpenQuoteContext` 批量创建提醒。
- List existing price alerts.
- 查询已有提醒。
- Delete alerts created by this tool from local keys.
- 按本地 key 精确删除本工具创建的提醒。
- Delete all alerts for a given symbol when explicitly requested.
- 明确指定时，可删除某个股票代码下的全部提醒。
- Update an alert by reminder key.
- 按 reminder key 更新提醒。
- Store created reminder keys in a local JSON file.
- 将创建成功的 reminder key 保存到本地 JSON。

## Requirements / 环境要求

- Python 3.10+
- FutuOpenD installed and running
- 已安装并启动 FutuOpenD
- Logged-in Futu / moomoo account
- 已登录富途 / moomoo 账号

Install FutuOpenD from the official OpenAPI page:

从官方 OpenAPI 页面安装 FutuOpenD：

[Futu OpenAPI Download](https://www.futunn.com/en/download/OpenAPI?lang=en-US)

Futu API docs:

富途 OpenAPI 文档：

[Futu OpenAPI Docs](https://openapi.futunn.com/futu-api-doc/en/)

## Installation / 安装

```bash
pip install -r requirements.txt
```

Copy the example files:

复制示例文件：

```bash
cp alerts.example.yaml alerts.yaml
cp created_reminders.example.json created_reminders.json
```

`alerts.yaml` and `created_reminders.json` are local private files and are ignored by git.

`alerts.yaml` 和 `created_reminders.json` 是本地私人文件，默认不会进入 git。

## FutuOpenD Setup / FutuOpenD 设置

Start FutuOpenD and make sure it listens on:

启动 FutuOpenD，并确认监听：

```text
127.0.0.1:11111
```

Quick connectivity check:

快速检查连接：

```bash
nc -vz 127.0.0.1 11111
```

If this fails, open FutuOpenD, log in, and check the port setting.

如果失败，请打开 FutuOpenD、完成登录，并检查端口配置。

## Alert Config / 提醒配置

Example:

示例：

```yaml
opend:
  host: "127.0.0.1"
  port: 11111

defaults:
  frequency: "always"
  sessions:
    - "US_PRE"
    - "OPEN"
    - "US_AFTER"
    - "US_OVERNIGHT"

alerts:
  - code: "US.GOOGL"
    direction: "up"
    price: 380
    note: "示例上涨提醒"
    group: "sell"
    enabled: true

  - code: "US.QQQM"
    direction: "down"
    price: 304
    note: "示例下跌提醒"
    group: "buy"
    enabled: true
```

Fields:

字段：

- `code`: Futu symbol, for example `US.GOOGL`, `HK.00700`.
- `code`：富途代码，例如 `US.GOOGL`、`HK.00700`。
- `direction`: `up` means price rises to the value; `down` means price falls to the value.
- `direction`：`up` 表示上涨到指定价格提醒；`down` 表示下跌到指定价格提醒。
- `price`: positive number.
- `price`：大于 0 的数字。
- `note`: reminder note, max 20 characters by default.
- `note`：提醒备注，默认最多 20 个字符。
- `group`: local label only, such as `sell`, `buy`, `risk`, `cleanup`.
- `group`：本地标签，例如 `sell`、`buy`、`risk`、`cleanup`。
- `enabled`: `false` skips the alert.
- `enabled`：`false` 时跳过该提醒。
- `frequency`: `always`, `only_once`, or `once_a_day`.
- `frequency`：支持 `always`、`only_once`、`once_a_day`。
- `sessions`: market sessions to use if supported by the current `futu-api`.
- `sessions`：提醒时段，取决于当前 `futu-api` 是否支持。

## Usage / 使用

Validate config:

校验配置：

```bash
python price_alerts.py validate --config alerts.yaml
```

Preview planned creations:

预览将创建的提醒：

```bash
python price_alerts.py dry-run --config alerts.yaml
```

Create alerts:

创建提醒：

```bash
python price_alerts.py create --config alerts.yaml --sleep 0.3
```

Use `--sleep` for bulk jobs because FutuOpenD may rate-limit frequent requests.

批量创建建议加 `--sleep`，因为 FutuOpenD 可能限制高频请求。

Force duplicate creation:

强制重复创建：

```bash
python price_alerts.py create --config alerts.yaml --force
```

List alerts:

查询提醒：

```bash
python price_alerts.py list
python price_alerts.py list --code US.GOOGL
```

Delete only reminders recorded in local `created_reminders.json`:

只删除本地 `created_reminders.json` 记录过的提醒：

```bash
python price_alerts.py delete-created --sleep 0.3
```

Delete all alerts for one symbol:

删除某个代码下的全部提醒：

```bash
python price_alerts.py delete-all --code US.GOOGL
```

Update an alert by key:

按 key 更新提醒：

```bash
python price_alerts.py update --code US.GOOGL --key 123456789 --direction up --price 385 --note "示例上涨提醒" --frequency always
```

## Created Records / 创建记录

Successful creations are written to local `created_reminders.json`:

创建成功后会写入本地 `created_reminders.json`：

```json
[
  {
    "code": "US.GOOGL",
    "direction": "up",
    "price": 380,
    "note": "示例上涨提醒",
    "group": "sell",
    "key": 123456789,
    "created_at": "2026-06-01T00:00:00"
  }
]
```

This file is useful for duplicate prevention and `delete-created`.

该文件用于防重复和 `delete-created` 精确删除。

## Publishing Safety / 发布安全

Do not commit real `alerts.yaml` or `created_reminders.json`.

不要提交真实的 `alerts.yaml` 或 `created_reminders.json`。

The repository includes:

仓库只包含：

- `alerts.example.yaml`
- `created_reminders.example.json`

The real local files are ignored by `.gitignore`.

真实本地文件已被 `.gitignore` 排除。

## Disclaimer / 免责声明

This project is a personal productivity tool for price reminders. It is not financial advice and does not execute trades.

本项目只是价格提醒辅助工具，不构成投资建议，也不会执行交易。
