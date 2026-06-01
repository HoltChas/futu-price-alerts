# Futu Price Alerts

一个只管理富途 / moomoo 到价提醒的命令行工具。它通过本机 FutuOpenD 的行情连接创建、查询、删除和修改价格提醒。

安全边界很明确：

- 不自动买卖。
- 不初始化交易上下文。
- 不调用 `unlock_trade`。
- 不调用 `place_order`。
- 不读取券商账户持仓。
- 只使用 `OpenQuoteContext` 调用价格提醒相关接口。

## 准备工作

1. 安装 FutuOpenD：官方入口见 [Futu OpenAPI download](https://www.futunn.com/en/download/OpenAPI?lang=en-US)。
2. 登录富途 / moomoo 账号。
3. 启动 FutuOpenD，并确认监听地址为 `127.0.0.1:11111`。
4. 安装 Python 依赖：

```bash
pip install -r requirements.txt
```

5. 复制示例配置：

```bash
cp alerts.example.yaml alerts.yaml
cp created_reminders.example.json created_reminders.json
```

`alerts.yaml` 和 `created_reminders.json` 是你的本地私人数据，默认已在 `.gitignore` 中排除。

## 配置格式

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
```

字段说明：

- `code`：富途股票代码，例如 `US.GOOGL`、`HK.00700`。
- `direction`：`up` 表示价格涨到指定价格提醒，`down` 表示价格跌到指定价格提醒。
- `price`：提醒价格，必须大于 0。
- `note`：备注，最多 20 个字符。
- `group`：本地分组标签，只写入本地记录，富途接口不使用。
- `enabled`：`false` 时跳过创建。
- `frequency`：支持 `always`、`only_once`、`once_a_day`。
- `sessions`：提醒时段。当前 SDK 不支持的时段会被跳过并打印 warning。

## 命令

校验配置：

```bash
python price_alerts.py validate --config alerts.yaml
```

预览，不真正创建：

```bash
python price_alerts.py dry-run --config alerts.yaml
```

批量创建：

```bash
python price_alerts.py create --config alerts.yaml --sleep 0.3
```

默认会根据本地 `created_reminders.json` 跳过相同的 `code + direction + price + note`。如果确实需要重复创建：

```bash
python price_alerts.py create --config alerts.yaml --force
```

查询已有提醒：

```bash
python price_alerts.py list
python price_alerts.py list --code US.GOOGL
```

只删除本工具创建并记录在 `created_reminders.json` 里的提醒：

```bash
python price_alerts.py delete-created --sleep 0.3
```

按股票代码删除该股票下全部提醒，包括手动创建或历史旧提醒：

```bash
python price_alerts.py delete-all --code US.GOOGL
```

按 key 修改某条提醒：

```bash
python price_alerts.py update --code US.GOOGL --key 123456789 --direction up --price 385 --note "示例上涨提醒" --frequency always
```

## 创建结果

创建成功后，工具会把返回的 reminder key 保存到本地 `created_reminders.json`：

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

你也可以在富途 App / moomoo App 里查看对应股票的到价提醒。

## 注意事项

- FutuOpenD 必须运行并登录。
- 富途接口可能有频率限制；批量创建/删除时建议使用 `--sleep 0.3`。
- `delete-all` 会删除指定股票下所有提醒，请确认后再用。
- 这个工具只做提醒，不提供投资建议，也不执行交易。
