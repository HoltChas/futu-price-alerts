#!/usr/bin/env python3
"""Batch create and manage Futu price reminders through quote APIs only."""

from __future__ import annotations

import argparse
import json
import re
import socket
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable


SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = SCRIPT_DIR / "alerts.yaml"
CREATED_FILE = SCRIPT_DIR / "created_reminders.json"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 11111
DEFAULT_FREQUENCY = "only_once"
DEFAULT_SESSIONS = ["US_PRE", "OPEN", "US_AFTER", "US_OVERNIGHT"]
DEFAULT_LIST_MARKETS = ["US", "HK", "SH", "SZ"]
CODE_RE = re.compile(r"^(US|HK|SH|SZ|SG|JP|AU|MY|CA)\.[A-Z0-9][A-Z0-9._-]*$")


class AppError(Exception):
    """User-facing error without a traceback."""


@dataclass(frozen=True)
class AlertSpec:
    code: str
    direction: str
    price: Decimal
    note: str
    group: str
    enabled: bool
    frequency: str
    sessions: list[str]

    @property
    def signature(self) -> tuple[str, str, str, str]:
        return (self.code, self.direction, decimal_to_text(self.price), self.note)


@dataclass(frozen=True)
class ValidatedConfig:
    host: str
    port: int
    alerts: list[AlertSpec]


def decimal_to_text(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def decimal_to_json_number(value: Decimal) -> int | float:
    if value == value.to_integral_value():
        return int(value)
    return float(value)


def normalize_token(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


def resolve_path(path_text: str | None, default_path: Path) -> Path:
    if not path_text:
        return default_path
    path = Path(path_text).expanduser()
    if path.is_absolute() or path.exists():
        return path
    script_relative = SCRIPT_DIR / path
    if script_relative.exists():
        return script_relative
    return path


def import_yaml():
    try:
        import yaml  # type: ignore
    except ImportError as exc:
        raise AppError("缺少 PyYAML，请先运行：pip install -r requirements.txt") from exc
    return yaml


def import_futu():
    try:
        from futu.common.constant import (  # type: ignore
            Market,
            PriceReminderFreq,
            PriceReminderMarketStatus,
            PriceReminderType,
            RET_OK,
            SetPriceReminderOp,
        )
        from futu.quote.open_quote_context import OpenQuoteContext  # type: ignore
    except ImportError as exc:
        raise AppError("缺少 futu-api，请先运行：pip install -r requirements.txt") from exc

    return {
        "Market": Market,
        "OpenQuoteContext": OpenQuoteContext,
        "PriceReminderFreq": PriceReminderFreq,
        "PriceReminderMarketStatus": PriceReminderMarketStatus,
        "PriceReminderType": PriceReminderType,
        "RET_OK": RET_OK,
        "SetPriceReminderOp": SetPriceReminderOp,
    }


def load_yaml_config(path: Path) -> dict[str, Any]:
    yaml = import_yaml()
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except FileNotFoundError as exc:
        raise AppError(f"找不到配置文件：{path}") from exc
    except yaml.YAMLError as exc:
        raise AppError(f"YAML 文件格式错误：{exc}") from exc
    except OSError as exc:
        raise AppError(f"读取配置文件失败：{path}，原因：{exc}") from exc

    if data is None:
        raise AppError("配置文件为空。")
    if not isinstance(data, dict):
        raise AppError("配置文件顶层必须是 YAML mapping/object。")
    return data


def parse_price(value: Any, field: str, errors: list[str]) -> Decimal:
    if isinstance(value, bool) or value is None:
        errors.append(f"{field}: price 必须是大于 0 的数字。")
        return Decimal("0")
    try:
        price = Decimal(str(value))
    except (InvalidOperation, ValueError):
        errors.append(f"{field}: price 必须是大于 0 的数字。")
        return Decimal("0")
    if not price.is_finite() or price <= 0:
        errors.append(f"{field}: price 必须大于 0。")
    return price


def validate_string(value: Any, field: str, errors: list[str], *, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        errors.append(f"{field}: 必须是字符串。")
        return ""
    if not allow_empty and not value.strip():
        errors.append(f"{field}: 不能为空。")
    return value.strip()


def validate_sessions(value: Any, field: str, errors: list[str]) -> list[str]:
    if value is None:
        return list(DEFAULT_SESSIONS)
    if not isinstance(value, list):
        errors.append(f"{field}: sessions 必须是字符串列表。")
        return []

    result: list[str] = []
    valid_names = {"US_PRE", "OPEN", "US_AFTER", "US_OVERNIGHT"}
    for idx, item in enumerate(value):
        item_field = f"{field}[{idx}]"
        if not isinstance(item, str) or not item.strip():
            errors.append(f"{item_field}: session 必须是非空字符串。")
            continue
        name = item.strip().upper()
        if name not in valid_names:
            errors.append(f"{item_field}: 不支持的 session：{item!r}。")
            continue
        result.append(name)
    return result


def validate_frequency(value: Any, field: str, errors: list[str]) -> str:
    if value is None:
        return DEFAULT_FREQUENCY
    if not isinstance(value, str):
        errors.append(f"{field}: frequency 必须是字符串。")
        return DEFAULT_FREQUENCY
    frequency = value.strip().lower()
    if frequency not in {"only_once", "always", "once_a_day"}:
        errors.append(f"{field}: frequency 只支持 only_once、always、once_a_day。")
    return frequency


def validate_config(raw: dict[str, Any]) -> ValidatedConfig:
    errors: list[str] = []

    opend = raw.get("opend") or {}
    if not isinstance(opend, dict):
        errors.append("opend: 必须是 mapping/object。")
        opend = {}

    host = opend.get("host", DEFAULT_HOST)
    if not isinstance(host, str) or not host.strip():
        errors.append("opend.host: 必须是非空字符串。")
        host = DEFAULT_HOST
    host = host.strip()

    port_value = opend.get("port", DEFAULT_PORT)
    if isinstance(port_value, bool):
        errors.append("opend.port: 必须是 1-65535 的端口数字。")
        port = DEFAULT_PORT
    else:
        try:
            port = int(port_value)
        except (TypeError, ValueError):
            errors.append("opend.port: 必须是 1-65535 的端口数字。")
            port = DEFAULT_PORT
    if port < 1 or port > 65535:
        errors.append("opend.port: 必须在 1-65535 之间。")

    defaults = raw.get("defaults") or {}
    if not isinstance(defaults, dict):
        errors.append("defaults: 必须是 mapping/object。")
        defaults = {}

    default_frequency = validate_frequency(defaults.get("frequency", DEFAULT_FREQUENCY), "defaults.frequency", errors)
    default_sessions = validate_sessions(defaults.get("sessions", DEFAULT_SESSIONS), "defaults.sessions", errors)

    raw_alerts = raw.get("alerts")
    if not isinstance(raw_alerts, list):
        errors.append("alerts: 必须是列表。")
        raw_alerts = []

    alerts: list[AlertSpec] = []
    for index, item in enumerate(raw_alerts):
        field = f"alerts[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{field}: 必须是 mapping/object。")
            continue

        code = validate_string(item.get("code"), f"{field}.code", errors).upper()
        if code and not CODE_RE.match(code):
            errors.append(f"{field}.code: 股票代码格式错误，应类似 US.GOOGL、HK.00700。")

        direction = validate_string(item.get("direction"), f"{field}.direction", errors).lower()
        if direction and direction not in {"up", "down"}:
            errors.append(f"{field}.direction: 只支持 up 或 down。")

        price = parse_price(item.get("price"), field, errors)

        note = item.get("note", "")
        if not isinstance(note, str):
            errors.append(f"{field}.note: 必须是字符串。")
            note = ""
        note = note.strip()
        if len(note) > 20:
            errors.append(f"{field}.note: 备注最多 20 个字符，当前 {len(note)} 个。")

        group = item.get("group", "")
        if group is None:
            group = ""
        if not isinstance(group, str):
            errors.append(f"{field}.group: 必须是字符串。")
            group = ""
        group = group.strip()

        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            errors.append(f"{field}.enabled: 必须是 true 或 false。")
            enabled = True

        frequency = validate_frequency(item.get("frequency", default_frequency), f"{field}.frequency", errors)
        sessions = validate_sessions(item.get("sessions", default_sessions), f"{field}.sessions", errors)

        alerts.append(
            AlertSpec(
                code=code,
                direction=direction,
                price=price,
                note=note,
                group=group,
                enabled=enabled,
                frequency=frequency,
                sessions=sessions,
            )
        )

    if errors:
        raise AppError("配置校验失败：\n- " + "\n- ".join(errors))

    return ValidatedConfig(host=host, port=port, alerts=alerts)


def load_validated_config(config_path: str | None) -> ValidatedConfig:
    path = resolve_path(config_path, DEFAULT_CONFIG)
    raw = load_yaml_config(path)
    return validate_config(raw)


def load_opend_config(config_path: Path) -> tuple[str, int]:
    raw = load_yaml_config(config_path)
    opend = raw.get("opend") or {}
    if not isinstance(opend, dict):
        raise AppError("opend: 必须是 mapping/object。")

    host = opend.get("host", DEFAULT_HOST)
    if not isinstance(host, str) or not host.strip():
        raise AppError("opend.host: 必须是非空字符串。")

    port_value = opend.get("port", DEFAULT_PORT)
    if isinstance(port_value, bool):
        raise AppError("opend.port: 必须是 1-65535 的端口数字。")
    try:
        port = int(port_value)
    except (TypeError, ValueError) as exc:
        raise AppError("opend.port: 必须是 1-65535 的端口数字。") from exc
    if port < 1 or port > 65535:
        raise AppError("opend.port: 必须在 1-65535 之间。")
    return host.strip(), port


def read_created_records(path: Path = CREATED_FILE) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
    except json.JSONDecodeError as exc:
        raise AppError(f"{path.name} 不是合法 JSON，请修复或备份后重建。错误：{exc}") from exc
    except OSError as exc:
        raise AppError(f"读取 {path.name} 失败：{exc}") from exc

    if not isinstance(data, list):
        raise AppError(f"{path.name} 顶层必须是列表。")
    records: list[dict[str, Any]] = []
    for item in data:
        if isinstance(item, dict):
            records.append(item)
    return records


def write_created_records(records: list[dict[str, Any]], path: Path = CREATED_FILE) -> None:
    try:
        with path.open("w", encoding="utf-8") as fh:
            json.dump(records, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    except OSError as exc:
        raise AppError(f"写入 {path.name} 失败：{exc}") from exc


def record_signature(record: dict[str, Any]) -> tuple[str, str, str, str] | None:
    try:
        code = str(record["code"]).upper()
        direction = str(record["direction"]).lower()
        price = Decimal(str(record["price"]))
        note = str(record.get("note", "")).strip()
    except (KeyError, InvalidOperation, ValueError):
        return None
    return (code, direction, decimal_to_text(price), note)


def existing_signatures(records: Iterable[dict[str, Any]]) -> set[tuple[str, str, str, str]]:
    signatures: set[tuple[str, str, str, str]] = set()
    for record in records:
        signature = record_signature(record)
        if signature:
            signatures.add(signature)
    return signatures


def choose_enum(enum_cls: Any, candidates: list[str], label: str, *, required: bool = True) -> Any | None:
    for name in candidates:
        if hasattr(enum_cls, name):
            return getattr(enum_cls, name)

    normalized_candidates = {normalize_token(name) for name in candidates}
    for name in dir(enum_cls):
        if normalize_token(name) in normalized_candidates:
            return getattr(enum_cls, name)

    if required:
        available = ", ".join(name for name in dir(enum_cls) if name.isupper())
        raise AppError(f"当前 futu-api 不兼容：找不到 {label}。可用枚举：{available}")
    return None


def resolve_direction_type(futu: dict[str, Any], direction: str) -> Any:
    if direction == "up":
        return choose_enum(
            futu["PriceReminderType"],
            ["PRICE_UP", "PriceReminderType_PriceUp", "PRICEUP"],
            "价格上涨提醒类型",
        )
    return choose_enum(
        futu["PriceReminderType"],
        ["PRICE_DOWN", "PriceReminderType_PriceDown", "PRICEDOWN"],
        "价格下跌提醒类型",
    )


def resolve_frequency(futu: dict[str, Any], frequency: str) -> Any:
    candidates_by_name = {
        "only_once": ["ONCE", "ONLY_ONCE", "ONLYONCE", "ONCE_ONLY", "PriceReminderFreq_OnlyOnce"],
        "always": ["ALWAYS", "PriceReminderFreq_Always"],
        "once_a_day": ["ONCE_A_DAY", "ONCEADAY", "DAILY", "PriceReminderFreq_OnceADay"],
    }
    return choose_enum(futu["PriceReminderFreq"], candidates_by_name[frequency], f"提醒频率 {frequency}")


def resolve_sessions(futu: dict[str, Any], session_names: list[str]) -> list[Any]:
    candidates_by_name = {
        "US_PRE": ["US_PRE", "USPRE", "PRE_MARKET", "PREMARKET"],
        "OPEN": ["OPEN", "REGULAR", "REGULAR_MARKET"],
        "US_AFTER": ["US_AFTER", "USAFTER", "AFTER_HOURS", "AFTERHOURS"],
        "US_OVERNIGHT": ["US_OVERNIGHT", "US_OVER_NIGHT", "USOVERNIGHT", "OVERNIGHT"],
    }
    values: list[Any] = []
    for name in session_names:
        value = choose_enum(
            futu["PriceReminderMarketStatus"],
            candidates_by_name[name],
            f"提醒时段 {name}",
            required=False,
        )
        if value is None:
            print(f"warning: 当前 futu-api 不支持 session={name}，已跳过。", file=sys.stderr)
            continue
        values.append(value)
    if not values:
        raise AppError("当前 futu-api 没有可用的提醒时段枚举，无法创建提醒。")
    return values


def check_port(host: str, port: int, timeout: float = 3.0) -> None:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return
    except OSError as exc:
        raise AppError(
            f"无法连接 FutuOpenD {host}:{port}。请确认 FutuOpenD 已启动、已登录，并且端口配置正确。底层错误：{exc}"
        ) from exc


@contextmanager
def open_quote_context(host: str, port: int):
    futu = import_futu()
    check_port(host, port)
    ctx = None
    try:
        ctx = futu["OpenQuoteContext"](host=host, port=port)
        yield futu, ctx
    except AppError:
        raise
    except Exception as exc:
        raise AppError(f"连接或调用 FutuOpenD 失败：{exc}") from exc
    finally:
        if ctx is not None:
            try:
                ctx.close()
            except Exception:
                pass


def print_alert(prefix: str, alert: AlertSpec, extra: str = "") -> None:
    base = (
        f"{prefix} code={alert.code} direction={alert.direction} "
        f"price={decimal_to_text(alert.price)} note={alert.note!r} group={alert.group!r}"
    )
    print(base + (f" {extra}" if extra else ""))


def command_validate(args: argparse.Namespace) -> int:
    config = load_validated_config(args.config)
    enabled_count = sum(1 for alert in config.alerts if alert.enabled)
    print(f"validate ok: {len(config.alerts)} 条提醒，enabled={enabled_count}，opend={config.host}:{config.port}")
    return 0


def command_dry_run(args: argparse.Namespace) -> int:
    config = load_validated_config(args.config)
    records = read_created_records()
    signatures = existing_signatures(records)

    planned = 0
    skipped = 0
    for alert in config.alerts:
        if not alert.enabled:
            print_alert("SKIP disabled", alert)
            skipped += 1
            continue
        if not args.force and alert.signature in signatures:
            print_alert("SKIP duplicate", alert)
            skipped += 1
            continue
        print_alert("DRY-RUN create", alert, f"frequency={alert.frequency} sessions={','.join(alert.sessions)}")
        planned += 1
    print(f"dry-run summary: planned={planned} skipped={skipped}")
    return 0


def command_create(args: argparse.Namespace) -> int:
    config = load_validated_config(args.config)
    records = read_created_records()
    signatures = existing_signatures(records)

    success = 0
    failed = 0
    skipped = 0

    with open_quote_context(config.host, config.port) as (futu, ctx):
        add_op = choose_enum(futu["SetPriceReminderOp"], ["ADD", "Add"], "新增提醒操作")
        for alert in config.alerts:
            if not alert.enabled:
                print_alert("SKIP disabled", alert)
                skipped += 1
                continue
            if not args.force and alert.signature in signatures:
                print_alert("SKIP duplicate", alert)
                skipped += 1
                continue

            reminder_type = resolve_direction_type(futu, alert.direction)
            reminder_freq = resolve_frequency(futu, alert.frequency)
            reminder_sessions = resolve_sessions(futu, alert.sessions)

            ret, data = ctx.set_price_reminder(
                code=alert.code,
                op=add_op,
                key=None,
                reminder_type=reminder_type,
                reminder_freq=reminder_freq,
                value=float(alert.price),
                note=alert.note,
                reminder_session_list=reminder_sessions,
            )

            if ret == futu["RET_OK"]:
                print_alert("CREATE ok", alert, f"ret={ret} key={data}")
                records.append(
                    {
                        "code": alert.code,
                        "direction": alert.direction,
                        "price": decimal_to_json_number(alert.price),
                        "note": alert.note,
                        "group": alert.group,
                        "key": data,
                        "created_at": datetime.now().replace(microsecond=0).isoformat(),
                    }
                )
                signatures.add(alert.signature)
                write_created_records(records)
                success += 1
            else:
                print_alert("CREATE failed", alert, f"ret={ret} error={data}")
                failed += 1

            if args.sleep > 0:
                time.sleep(args.sleep)

    print(f"create summary: success={success} failed={failed} skipped={skipped} saved={CREATED_FILE}")
    return 1 if failed else 0


def resolve_connection_from_args(args: argparse.Namespace) -> tuple[str, int]:
    host = DEFAULT_HOST
    port = DEFAULT_PORT
    config_path = resolve_path(getattr(args, "config", None), DEFAULT_CONFIG)
    if config_path.exists():
        try:
            host, port = load_opend_config(config_path)
        except AppError:
            if getattr(args, "config", None):
                raise
    if getattr(args, "host", None):
        host = args.host
    if getattr(args, "port", None):
        port = args.port
    return host, port


def command_list(args: argparse.Namespace) -> int:
    host, port = resolve_connection_from_args(args)
    code = args.code.upper() if args.code else None
    if code and not CODE_RE.match(code):
        raise AppError("股票代码格式错误，应类似 US.GOOGL、HK.00700。")

    printed = False
    with open_quote_context(host, port) as (futu, ctx):
        if code:
            ret, data = ctx.get_price_reminder(code=code)
            if ret != futu["RET_OK"]:
                raise AppError(f"查询失败：ret={ret} error={data}")
            print_dataframe(data)
            return 0

        markets = args.market or DEFAULT_LIST_MARKETS
        for market_name in markets:
            market = choose_enum(futu["Market"], [market_name.upper()], f"市场 {market_name}", required=False)
            if market is None:
                print(f"warning: 当前 futu-api 不支持 market={market_name}，已跳过。", file=sys.stderr)
                continue
            ret, data = ctx.get_price_reminder(market=market)
            if ret != futu["RET_OK"]:
                print(f"warning: 查询 market={market_name} 失败：ret={ret} error={data}", file=sys.stderr)
                continue
            if is_empty_dataframe(data):
                continue
            print(f"market={market_name.upper()}")
            print_dataframe(data)
            printed = True

    if not printed:
        print("未查询到价格提醒，或当前市场查询均无结果。")
    return 0


def command_delete_all(args: argparse.Namespace) -> int:
    host, port = resolve_connection_from_args(args)
    code = args.code.upper()
    if not CODE_RE.match(code):
        raise AppError("股票代码格式错误，应类似 US.GOOGL、HK.00700。")

    with open_quote_context(host, port) as (futu, ctx):
        del_all_op = choose_enum(futu["SetPriceReminderOp"], ["DEL_ALL", "DELETE_ALL", "DELALL"], "删除全部提醒操作")
        ret, data = ctx.set_price_reminder(code=code, op=del_all_op)
        if ret != futu["RET_OK"]:
            raise AppError(f"删除失败：code={code} ret={ret} error={data}")
        print(f"DELETE-ALL ok code={code} ret={ret} key={data}")

    records = read_created_records()
    kept = [record for record in records if str(record.get("code", "")).upper() != code]
    removed = len(records) - len(kept)
    if removed:
        write_created_records(kept)
        print(f"本地 {CREATED_FILE.name} 已移除 {removed} 条 {code} 记录。")
    return 0


def command_delete_created(args: argparse.Namespace) -> int:
    host, port = resolve_connection_from_args(args)
    target_code = args.code.upper() if args.code else None
    if target_code and not CODE_RE.match(target_code):
        raise AppError("股票代码格式错误，应类似 US.GOOGL、HK.00700。")

    records = read_created_records()
    targets: list[dict[str, Any]] = []
    for record in records:
        code = str(record.get("code", "")).upper()
        if target_code and code != target_code:
            continue
        targets.append(record)

    if not targets:
        print("没有找到需要删除的本地创建记录。")
        return 0

    success = 0
    failed = 0
    deleted_pairs: set[tuple[str, int]] = set()

    with open_quote_context(host, port) as (futu, ctx):
        del_op = choose_enum(futu["SetPriceReminderOp"], ["DEL", "DELETE"], "删除提醒操作")
        for record in targets:
            code = str(record.get("code", "")).upper()
            try:
                key = int(record.get("key"))
            except (TypeError, ValueError):
                print(f"DELETE-CREATED failed code={code} key={record.get('key')} error=本地 key 无效")
                failed += 1
                continue
            if not CODE_RE.match(code) or key <= 0:
                print(f"DELETE-CREATED failed code={code} key={key} error=本地记录无效")
                failed += 1
                continue

            ret, data = ctx.set_price_reminder(code=code, op=del_op, key=key)
            if ret == futu["RET_OK"]:
                print(f"DELETE-CREATED ok code={code} key={key} ret={ret}")
                deleted_pairs.add((code, key))
                success += 1
            else:
                print(f"DELETE-CREATED failed code={code} key={key} ret={ret} error={data}")
                failed += 1

            if args.sleep > 0:
                time.sleep(args.sleep)

    if deleted_pairs and not args.keep_local:
        remaining: list[dict[str, Any]] = []
        for record in records:
            code = str(record.get("code", "")).upper()
            try:
                key = int(record.get("key"))
            except (TypeError, ValueError):
                remaining.append(record)
                continue
            if (code, key) not in deleted_pairs:
                remaining.append(record)
        write_created_records(remaining)

    print(f"delete-created summary: success={success} failed={failed} local_removed={0 if args.keep_local else success}")
    return 1 if failed else 0


def command_update(args: argparse.Namespace) -> int:
    host, port = resolve_connection_from_args(args)
    code = args.code.upper()
    if not CODE_RE.match(code):
        raise AppError("股票代码格式错误，应类似 US.GOOGL、HK.00700。")
    if args.key <= 0:
        raise AppError("key 必须是正整数。")
    direction = args.direction.lower()
    if direction not in {"up", "down"}:
        raise AppError("direction 只支持 up 或 down。")
    price = parse_update_price(args.price)
    note = args.note or ""
    if len(note) > 20:
        raise AppError(f"备注最多 20 个字符，当前 {len(note)} 个。")
    frequency = validate_frequency(args.frequency, "frequency", [])
    sessions = [item.strip().upper() for item in args.sessions] if args.sessions else list(DEFAULT_SESSIONS)
    invalid_sessions = [item for item in sessions if item not in {"US_PRE", "OPEN", "US_AFTER", "US_OVERNIGHT"}]
    if invalid_sessions:
        raise AppError(f"不支持的 session：{', '.join(invalid_sessions)}")

    with open_quote_context(host, port) as (futu, ctx):
        modify_op = choose_enum(futu["SetPriceReminderOp"], ["MODIFY", "Modify"], "修改提醒操作")
        ret, data = ctx.set_price_reminder(
            code=code,
            op=modify_op,
            key=args.key,
            reminder_type=resolve_direction_type(futu, direction),
            reminder_freq=resolve_frequency(futu, frequency),
            value=float(price),
            note=note,
            reminder_session_list=resolve_sessions(futu, sessions),
        )
        if ret != futu["RET_OK"]:
            raise AppError(f"修改失败：code={code} key={args.key} ret={ret} error={data}")
        print(f"UPDATE ok code={code} key={args.key} direction={direction} price={decimal_to_text(price)} ret={ret}")
    return 0


def parse_update_price(value: Any) -> Decimal:
    errors: list[str] = []
    price = parse_price(value, "price", errors)
    if errors:
        raise AppError(errors[0])
    return price


def is_empty_dataframe(value: Any) -> bool:
    empty = getattr(value, "empty", None)
    if isinstance(empty, bool):
        return empty
    return False


def print_dataframe(value: Any) -> None:
    if is_empty_dataframe(value):
        print("无价格提醒。")
        return
    to_string = getattr(value, "to_string", None)
    if callable(to_string):
        print(to_string(index=False))
    else:
        print(value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="富途价格提醒批量创建工具")
    subparsers = parser.add_subparsers(dest="command", required=True)

    validate = subparsers.add_parser("validate", help="检查 alerts.yaml")
    validate.add_argument("--config", default=str(DEFAULT_CONFIG), help="配置文件路径")
    validate.set_defaults(func=command_validate)

    dry_run = subparsers.add_parser("dry-run", help="只打印将要创建的提醒")
    dry_run.add_argument("--config", default=str(DEFAULT_CONFIG), help="配置文件路径")
    dry_run.add_argument("--force", action="store_true", help="忽略本地重复记录")
    dry_run.set_defaults(func=command_dry_run)

    create = subparsers.add_parser("create", help="批量创建价格提醒")
    create.add_argument("--config", default=str(DEFAULT_CONFIG), help="配置文件路径")
    create.add_argument("--force", action="store_true", help="允许重复创建相同提醒")
    create.add_argument("--sleep", type=float, default=0.0, help="每次创建后的暂停秒数，可用于规避接口频率限制")
    create.set_defaults(func=command_create)

    list_cmd = subparsers.add_parser("list", help="查询已有价格提醒")
    list_cmd.add_argument("--config", default=None, help="可选配置文件路径，用于读取 opend host/port")
    list_cmd.add_argument("--host", default=None, help="FutuOpenD host")
    list_cmd.add_argument("--port", type=int, default=None, help="FutuOpenD port")
    list_cmd.add_argument("--code", default=None, help="只查询某个股票代码")
    list_cmd.add_argument("--market", action="append", help="查询市场，可重复传入，例如 --market US --market HK")
    list_cmd.set_defaults(func=command_list)

    delete_all = subparsers.add_parser("delete-all", help="按股票代码删除全部提醒")
    delete_all.add_argument("--config", default=None, help="可选配置文件路径，用于读取 opend host/port")
    delete_all.add_argument("--host", default=None, help="FutuOpenD host")
    delete_all.add_argument("--port", type=int, default=None, help="FutuOpenD port")
    delete_all.add_argument("--code", required=True, help="股票代码，例如 US.GOOGL")
    delete_all.set_defaults(func=command_delete_all)

    delete_created = subparsers.add_parser("delete-created", help="删除 created_reminders.json 里记录的提醒")
    delete_created.add_argument("--config", default=None, help="可选配置文件路径，用于读取 opend host/port")
    delete_created.add_argument("--host", default=None, help="FutuOpenD host")
    delete_created.add_argument("--port", type=int, default=None, help="FutuOpenD port")
    delete_created.add_argument("--code", default=None, help="可选：只删除某个股票代码")
    delete_created.add_argument("--keep-local", action="store_true", help="删除富途提醒后保留本地记录")
    delete_created.add_argument("--sleep", type=float, default=0.0, help="每次删除后的暂停秒数")
    delete_created.set_defaults(func=command_delete_created)

    update = subparsers.add_parser("update", help="按 key 修改价格提醒")
    update.add_argument("--config", default=None, help="可选配置文件路径，用于读取 opend host/port")
    update.add_argument("--host", default=None, help="FutuOpenD host")
    update.add_argument("--port", type=int, default=None, help="FutuOpenD port")
    update.add_argument("--code", required=True, help="股票代码，例如 US.GOOGL")
    update.add_argument("--key", required=True, type=int, help="价格提醒 key")
    update.add_argument("--direction", required=True, choices=["up", "down"], help="提醒方向")
    update.add_argument("--price", required=True, help="提醒价格")
    update.add_argument("--note", default="", help="备注，最多 20 个字符")
    update.add_argument("--frequency", default=DEFAULT_FREQUENCY, choices=["only_once", "always", "once_a_day"])
    update.add_argument("--sessions", nargs="*", help="提醒时段，例如 US_PRE OPEN US_AFTER US_OVERNIGHT")
    update.set_defaults(func=command_update)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except AppError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("已取消。", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
