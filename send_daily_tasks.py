#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 tasks.txt 里的每日任务发到手机/聊天工具。

支持的渠道（config.json 里配哪个就发哪个，可同时配多个）：
    pushplus     PushPlus 微信推送        token
    serverchan   Server 酱               sendkey
    bark         Bark（iPhone）          device_key
    wecom_bot    企业微信群机器人         webhook
    dingtalk     钉钉群机器人             webhook (+ secret)
    telegram     Telegram Bot            bot_token + chat_id
    email        邮件                    smtp_host + username + password + to
    aliyun       阿里云短信（需审核模板）  phone + access_key_id + ...
    twilio       Twilio 短信              phone 或 to + account_sid + auth_token

用法:
    python send_daily_tasks.py               # 发送到所有已启用的渠道
    python send_daily_tasks.py --dry-run     # 只打印各渠道将要发送的内容
    python send_daily_tasks.py --check       # 检查配置
    python send_daily_tasks.py --only pushplus

只依赖 Python 标准库。
"""

import argparse
import base64
import datetime
import hashlib
import hmac
import json
import pathlib
import re
import smtplib
import os
import sys
import time
import urllib.parse
import urllib.request
import uuid
from email.message import EmailMessage

BASE = pathlib.Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.json"
TASKS_PATH = BASE / "tasks.txt"
LOG_DIR = BASE / "logs"

WEEKDAYS = "一二三四五六日"

REQUIRED = {
    "pushplus": ("token",),
    "serverchan": ("sendkey",),
    "bark": ("device_key",),
    "wecom_bot": ("webhook",),
    "dingtalk": ("webhook",),
    "telegram": ("bot_token", "chat_id"),
    "email": ("smtp_host", "username", "password", "to"),
    "aliyun": ("phone", "access_key_id", "access_key_secret", "sign_name", "template_code"),
    "twilio": ("account_sid", "auth_token", "from", "to"),
}


def _safe_stdio():
    """pythonw 下 sys.stdout 是 None；控制台是 GBK 时也可能编码失败，这里都兜住。"""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
            continue
        try:
            if getattr(stream, "isatty", lambda: False)():
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


# ---------------------------------------------------------------- 读取输入

def read_tasks(path: pathlib.Path):
    if not path.exists():
        return []
    tasks = []
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = line.lstrip("-*·• \t").strip()
        if line:
            tasks.append(line)
    return tasks


DATE_RE = re.compile(r"^(\d{1,2})\s*[.\-/月]\s*(\d{1,2})\s*(?:日|号)?\s*(\S.*)$")


def schedule_items(tasks, today=None):
    """固定项原样保留；以「12.15 …」开头的按日期算倒计时，过期自动隐藏。"""
    today = today or datetime.date.today()
    fixed, dated = [], []
    for task in tasks:
        match = DATE_RE.match(task)
        if not match:
            fixed.append({"text": task, "days": None})
            continue
        month, day = int(match.group(1)), int(match.group(2))
        rest = match.group(3).strip()
        if not (1 <= month <= 12 and 1 <= day <= 31):
            fixed.append({"text": task, "days": None})
            continue
        if (month - today.month) % 12 > 6:  # 半年以前，视为过期
            continue
        year = today.year if month >= today.month else today.year + 1
        try:
            when = datetime.date(year, month, day)
        except ValueError:
            fixed.append({"text": task, "days": None})
            continue
        days = (when - today).days
        if days < 0:
            continue
        dated.append({"text": rest, "days": days, "date": when})
    dated.sort(key=lambda item: item["date"])
    return fixed + dated


def format_item(item):
    if item["days"] is None:
        return item["text"]
    when = item["date"]
    head = f"{when.month}月{when.day}日 {item['text']}"
    if item["days"] == 0:
        return f"【今天】{head}"
    return f"{head}（还有 {item['days']} 天）"


TIME_PREFIX = re.compile(r"^\s*\d{1,2}\s*[：:]\s*\d{2}\s*[-–~至]\s*\d{1,2}\s*[：:]\s*\d{2}\s*")


def short_label(text):
    """把「18：00-20：00 电工」这种串压成「电工」，用于标题摘要。"""
    return TIME_PREFIX.sub("", text).strip() or text.strip()


def build_title(items, default_title, mode):
    """标题默认改成摘要：微信会话列表/通知预览只看得到标题这一行。"""
    if mode != "summary" or not items:
        return default_title
    dated = [item for item in items if item["days"] is not None]
    if not dated:
        return f"{default_title}｜共 {len(items)} 项"
    near = " · ".join(
        f"{short_label(item['text'])}{item['days']}天" for item in dated[:2]
    )
    return f"共 {len(items)} 项｜{near}"


def build_body(items):
    """推送用的多行正文。"""
    today = datetime.datetime.now()
    lines = [f"{today.month}月{today.day}日 星期{WEEKDAYS[today.weekday()]}"]
    if items:
        lines.append(f"共 {len(items)} 项：")
        lines.extend(f"{i}. {format_item(item)}" for i, item in enumerate(items, 1))
    else:
        lines.append("清单上没有待办事项了，记得更新 tasks.txt。")
    return "\n".join(lines)


def build_sms_text(items, title, max_chars):
    """短信用的单行文本（70 字一条，超长会被拆成多条，所以这里可截断）。"""
    today = datetime.datetime.now()
    head = f"{today.month}月{today.day}日 {title}"
    if not items:
        return f"{head}：清单上没有待办事项了。"
    text = f"{head}：" + "；".join(
        f"{i}.{format_item(item)}" for i, item in enumerate(items, 1)
    )
    if max_chars and len(text) > max_chars:
        text = text[: max_chars - 1] + "…"
    return text


def mask(value: str) -> str:
    v = str(value)
    if len(v) <= 8:
        return v[:2] + "***"
    return v[:4] + "***" + v[-4:]


# ---------------------------------------------------------------- 各渠道发送

def _post_json(url, payload, headers=None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json; charset=utf-8")
    for key, value in (headers or {}).items():
        req.add_header(key, value)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def send_pushplus(cfg, title, body):
    channel = (cfg.get("channel") or "wechat").strip()
    payload = {
        "token": cfg["token"],
        "title": title,
        "content": body,
        "template": "txt",
        "channel": channel,
    }
    # 多渠道（如 wechat,app）要走 batchSend 接口
    url = "https://www.pushplus.plus/batchSend" if "," in channel else "https://www.pushplus.plus/send"
    raw = _post_json(url, payload)
    data = json.loads(raw)
    if data.get("code") == 999:
        # PushPlus 防刷：相同内容 1 小时内多次推送会被拒。说明已经送达过，不算失败。
        return "skipped: 相同内容近期已推送过（PushPlus 防刷限制）"
    if data.get("code") != 200:
        raise RuntimeError(f"PushPlus 失败: {raw}")
    return f"ok ({channel})"


def send_serverchan(cfg, title, body):
    url = f"https://sctapi.ftqq.com/{cfg['sendkey']}.send"
    data = urllib.parse.urlencode({"title": title, "desp": body}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    payload = json.loads(raw)
    if payload.get("code") not in (0, None):
        raise RuntimeError(f"Server酱失败: {raw}")
    return "ok"


def send_bark(cfg, title, body):
    server = (cfg.get("server") or "https://api.day.app").rstrip("/")
    raw = _post_json(
        f"{server}/push",
        {"device_key": cfg["device_key"], "title": title, "body": body},
    )
    data = json.loads(raw)
    if data.get("code") not in (200, 0, None):
        raise RuntimeError(f"Bark 失败: {raw}")
    return "ok"


def send_wecom_bot(cfg, title, body):
    raw = _post_json(cfg["webhook"], {"msgtype": "text", "text": {"content": f"{title}\n{body}"}})
    data = json.loads(raw)
    if data.get("errcode") not in (0, None):
        raise RuntimeError(f"企业微信失败: {raw}")
    return "ok"


def send_dingtalk(cfg, title, body):
    url = cfg["webhook"]
    secret = (cfg.get("secret") or "").strip()
    if secret:
        stamp = str(round(time.time() * 1000))
        sign_str = f"{stamp}\n{secret}"
        sign = base64.b64encode(
            hmac.new(secret.encode(), sign_str.encode(), hashlib.sha256).digest()
        ).decode()
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}timestamp={stamp}&sign={urllib.parse.quote_plus(sign)}"
    raw = _post_json(url, {"msgtype": "text", "text": {"content": f"{title}\n{body}"}})
    data = json.loads(raw)
    if data.get("errcode") not in (0, None):
        raise RuntimeError(f"钉钉失败: {raw}")
    return "ok"


def send_telegram(cfg, title, body):
    token = cfg["bot_token"]
    raw = _post_json(
        f"https://api.telegram.org/bot{token}/sendMessage",
        {"chat_id": cfg["chat_id"], "text": f"{title}\n{body}", "disable_web_page_preview": True},
    )
    data = json.loads(raw)
    if not data.get("ok"):
        raise RuntimeError(f"Telegram 失败: {raw}")
    return "ok"


def send_email(cfg, title, body):
    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = cfg["username"]
    msg["To"] = cfg["to"]
    msg.set_content(body + "\n")
    host = cfg["smtp_host"]
    port = int(cfg.get("smtp_port") or 465)
    use_ssl = bool(cfg.get("ssl", port == 465))
    if use_ssl:
        server = smtplib.SMTP_SSL(host, port, timeout=30)
    else:
        server = smtplib.SMTP(host, port, timeout=30)
    try:
        if not use_ssl:
            server.starttls()
        server.login(cfg["username"], cfg["password"])
        server.send_message(msg)
    finally:
        server.quit()
    return "ok"


def _pe(s):
    return urllib.parse.quote(str(s), safe="~")


def send_aliyun(cfg, title, body, sms_text):
    params = {
        "AccessKeyId": cfg["access_key_id"],
        "Action": "SendSms",
        "Format": "JSON",
        "PhoneNumbers": cfg["phone"],
        "RegionId": cfg.get("region", "cn-hangzhou"),
        "SignName": cfg["sign_name"],
        "SignatureMethod": "HMAC-SHA1",
        "SignatureNonce": str(uuid.uuid4()),
        "SignatureVersion": "1.0",
        "TemplateCode": cfg["template_code"],
        "TemplateParam": json.dumps(
            {cfg.get("template_param_key", "content"): sms_text}, ensure_ascii=False
        ),
        "Timestamp": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "Version": "2017-05-25",
    }
    canonical = "&".join(f"{_pe(k)}={_pe(v)}" for k, v in sorted(params.items()))
    string_to_sign = "GET&%2F&" + _pe(canonical)
    key = (cfg["access_key_secret"] + "&").encode()
    signature = base64.b64encode(
        hmac.new(key, string_to_sign.encode(), hashlib.sha1).digest()
    ).decode()
    url = "https://dysmsapi.aliyuncs.com/?" + canonical + "&Signature=" + _pe(signature)
    with urllib.request.urlopen(urllib.request.Request(url, method="GET"), timeout=30) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    data = json.loads(raw)
    if data.get("Code") != "OK":
        raise RuntimeError(f"阿里云短信失败: {raw}")
    return data.get("BizId") or "ok"


def send_twilio(cfg, title, body, sms_text):
    sid = cfg["account_sid"]
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
    data = urllib.parse.urlencode(
        {"To": cfg.get("to") or cfg.get("phone"), "From": cfg["from"], "Body": sms_text}
    ).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header(
        "Authorization",
        "Basic " + base64.b64encode(f"{sid}:{cfg['auth_token']}".encode()).decode(),
    )
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
    return json.loads(raw).get("sid", "ok")


SENDERS = {
    "pushplus": lambda c, t, b, s: send_pushplus(c, t, b),
    "serverchan": lambda c, t, b, s: send_serverchan(c, t, b),
    "bark": lambda c, t, b, s: send_bark(c, t, b),
    "wecom_bot": lambda c, t, b, s: send_wecom_bot(c, t, b),
    "dingtalk": lambda c, t, b, s: send_dingtalk(c, t, b),
    "telegram": lambda c, t, b, s: send_telegram(c, t, b),
    "email": lambda c, t, b, s: send_email(c, t, b),
    "aliyun": lambda c, t, b, s: send_aliyun(c, t, b, s),
    "twilio": lambda c, t, b, s: send_twilio(c, t, b, s),
}


# ---------------------------------------------------------------- 配置与主流程

def env_channels():
    """从环境变量读渠道配置，方便 GitHub Actions / Docker 用 Secrets 注入，不用提交 config.json。"""
    import os as _os

    def get(*names):
        for name in names:
            value = (_os.environ.get(name) or "").strip()
            if value:
                return value
        return ""

    found = []
    token = get("PUSHPLUS_TOKEN")
    if token:
        found.append({"type": "pushplus", "token": token, "channel": get("PUSHPLUS_CHANNEL") or "wechat"})
    sendkey = get("SERVERCHAN_SENDKEY")
    if sendkey:
        found.append({"type": "serverchan", "sendkey": sendkey})
    device = get("BARK_DEVICE_KEY")
    if device:
        found.append(
            {"type": "bark", "device_key": device, "server": get("BARK_SERVER") or "https://api.day.app"}
        )
    webhook = get("WECOM_WEBHOOK")
    if webhook:
        found.append({"type": "wecom_bot", "webhook": webhook})
    webhook = get("DINGTALK_WEBHOOK")
    if webhook:
        found.append({"type": "dingtalk", "webhook": webhook, "secret": get("DINGTALK_SECRET")})
    bot_token, chat_id = get("TELEGRAM_BOT_TOKEN"), get("TELEGRAM_CHAT_ID")
    if bot_token and chat_id:
        found.append({"type": "telegram", "bot_token": bot_token, "chat_id": chat_id})
    smtp_host, mail_to = get("SMTP_HOST"), get("MAIL_TO")
    if smtp_host and mail_to:
        found.append(
            {
                "type": "email",
                "smtp_host": smtp_host,
                "smtp_port": get("SMTP_PORT") or 465,
                "username": get("SMTP_USER"),
                "password": get("SMTP_PASS"),
                "to": mail_to,
            }
        )
    phone = get("ALIYUN_PHONE") or get("SMS_PHONE")
    if phone and get("ALIYUN_ACCESS_KEY_ID"):
        found.append(
            {
                "type": "aliyun",
                "phone": phone,
                "access_key_id": get("ALIYUN_ACCESS_KEY_ID"),
                "access_key_secret": get("ALIYUN_ACCESS_KEY_SECRET"),
                "sign_name": get("ALIYUN_SIGN_NAME"),
                "template_code": get("ALIYUN_TEMPLATE_CODE"),
            }
        )
    for item in found:
        item["enabled"] = True
    return found


def load_channels(cfg):
    """兼容两种写法：顶层 channels 数组，或旧版 provider/twilio/aliyun 单渠道。"""
    entries = cfg.get("channels")
    if not entries:
        old = []
        provider = (cfg.get("provider") or "").strip().lower()
        if provider in ("aliyun", "twilio"):
            block = dict(cfg.get(provider) or {})
            block.setdefault("phone", cfg.get("phone"))
            block["type"] = provider
            old.append(block)
        entries = old
    channels = []
    for entry in entries:
        item = dict(entry)
        item["type"] = (item.get("type") or "").strip().lower()
        channels.append(item)

    # 环境变量里的渠道：同类型已启用则不重复添加
    active_types = {c["type"] for c in channels if c.get("enabled", True)}
    for item in env_channels():
        if item["type"] not in active_types:
            channels.append(item)
    return channels


def check_channels(channels):
    """返回 (有问题的渠道, 填写完整可用的渠道)。"""
    problems, ready = [], []
    for ch in channels:
        if not ch.get("enabled", True):
            continue
        kind = ch["type"]
        if kind not in REQUIRED:
            problems.append(f"未知渠道类型 {kind!r}，可用: {', '.join(REQUIRED)}")
            continue
        missing = [f for f in REQUIRED[kind] if not str(ch.get(f, "")).strip()]
        if missing:
            problems.append(f"{kind} 缺字段: {', '.join(missing)}")
        else:
            ready.append(ch)
    return problems, ready


def preview(channels, body, sms_text):
    for ch in channels:
        if not ch.get("enabled", True):
            continue
        kind = ch["type"]
        if kind in ("aliyun", "twilio"):
            print(f"[{kind}] 短信正文: {sms_text}")
        else:
            print(f"[{kind}] {body}")


def write_log(line):
    LOG_DIR.mkdir(exist_ok=True)
    log_file = LOG_DIR / (datetime.date.today().isoformat() + ".log")
    stamp = datetime.datetime.now().strftime("%H:%M:%S")
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write(f"[{stamp}] {line}\n")


def main():
    _safe_stdio()
    parser = argparse.ArgumentParser(description="发送每日任务提醒")
    parser.add_argument("--dry-run", action="store_true", help="只打印内容，不发送")
    parser.add_argument("--check", action="store_true", help="只检查配置")
    parser.add_argument("--only", default="", help="只发某个渠道，如 pushplus")
    parser.add_argument("--tasks", default=str(TASKS_PATH), help="任务文件路径")
    args = parser.parse_args()

    if CONFIG_PATH.exists():
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    else:
        # 云端跑（GitHub Actions）时通常不提交 config.json，渠道全部来自环境变量
        cfg = {}
    channels = load_channels(cfg)

    problems, ready = check_channels(channels)
    if args.check:
        ready_types = {c["type"] for c in ready}
        seen = []
        for ch in channels:
            kind = ch.get("type")
            if kind in seen:
                continue
            seen.append(kind)
            print(f"  [{'OK' if kind in ready_types else '--'}] {kind}")
        if problems:
            print("配置有问题:")
            for p in problems:
                print("  - " + p)
            return 1
        if not ready:
            print("还没有启用任何渠道。")
            return 1
        print("可用渠道: " + ", ".join(c["type"] for c in ready))
        return 0
    if not ready and not problems:
        print("还没有配置任何推送渠道，跳过发送。（在 config.json 里启用一个渠道，或设置 PUSHPLUS_TOKEN 等环境变量）")
        write_log("SKIP not-configured")
        return 0
    if problems:
        for p in problems:
            print("配置问题: " + p, file=sys.stderr)
        write_log("CONFIG-ERROR " + "; ".join(problems))
        return 2

    tasks = read_tasks(pathlib.Path(args.tasks))
    items = schedule_items(tasks)
    message_cfg = cfg.get("message") or {}
    base_title = message_cfg.get("title", "每日任务提醒")
    title_mode = (message_cfg.get("title_mode") or "summary").strip().lower()
    title = build_title(items, base_title, title_mode)
    sms_text = build_sms_text(items, base_title, int(message_cfg.get("max_chars", 300)))
    body = build_body(items)

    print(f"任务条数: {len(items)}（原始 {len(tasks)} 行）")
    print(f"标题: {title}")
    print(body)

    targets = [c for c in ready if not args.only or c["type"] == args.only]
    if not targets:
        print(f"没有匹配的渠道（--only {args.only}）")
        return 2

    if args.dry_run:
        print("\n--dry-run 预览:")
        preview(targets, body, sms_text)
        write_log(f"DRY-RUN channels={','.join(c['type'] for c in targets)} items={len(tasks)}")
        return 0

    failed = 0
    for ch in targets:
        kind = ch["type"]
        try:
            ref = SENDERS[kind](ch, title, body, sms_text)
            print(f"OK  {kind}: {ref}")
            write_log(f"OK {kind} ref={ref} items={len(tasks)}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"FAIL {kind}: {exc}", file=sys.stderr)
            write_log(f"FAIL {kind} error={exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
