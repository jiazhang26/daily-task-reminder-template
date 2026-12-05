# 每日任务提醒（多渠道）

每天 09:00 读 `tasks.txt`，把当天的任务清单推到你手机上——推送、邮件、短信都行，
在 `config.json` 里启用哪个渠道就发哪个，可以同时启用多个。

## 为什么不止短信

翻了一遍 GitHub 上的同类项目，结论很一致：国内自动化脚本（青龙面板生态的 `sendNotify.py`、
[Notify-Scheduler](https://github.com/TommyMerlin/Notify-Scheduler)、各种签到脚本）默认都走**推送**而不是短信，
因为短信要实名、要审核签名和模板（1–2 天）、按条计费、单条 70 字，清单一长就被拆成多条。
推送渠道免费、免审核、不限字数，效果是一样的——手机照样弹通知。

所以这个脚本把两套都做了：推送当默认，短信留给你确实需要的时候。

## 文件说明

| 文件 | 作用 |
| --- | --- |
| `tasks.txt` | 你的每日任务清单，一行一条，随时改，改完立刻生效 |
| `config.json` | 渠道配置（密钥放这里，**别发给别人、别提交 git**） |
| `config.example.json` | 配置模板，所有渠道的字段都列好了 |
| `send_daily_tasks.py` | 发送脚本（只用 Python 标准库） |
| `selftest_offline.py` | 离线自检：拦截网络请求，验证 9 个渠道的 URL/参数 |
| `Install-ScheduledTask.ps1` | 注册/卸载每天 09:00 的 Windows 计划任务 |
| `logs/` | 运行日志，失败原因看这里 |

## 支持的渠道

| 渠道 | type | 需要什么 | 费用 | 审核 |
| --- | --- | --- | --- | --- |
| PushPlus（微信） | `pushplus` | token（需实名认证） | 免费 200 条/天 | 免审核 |
| Server 酱（微信） | `serverchan` | SendKey | 免费额度 | 无 |
| Bark（iPhone） | `bark` | 设备 Key | 免费 | 无 |
| 企业微信群机器人 | `wecom_bot` | 群机器人 Webhook | 免费 | 无 |
| 钉钉群机器人 | `dingtalk` | Webhook（+加签 secret） | 免费 | 无 |
| Telegram Bot | `telegram` | bot_token + chat_id | 免费 | 无 |
| 邮件 | `email` | SMTP 地址 + 授权码 | 免费 | 无 |
| 阿里云短信 | `aliyun` | AK/SK + 签名 + 模板 | ~0.045 元/条 | 签名+模板审核 1–2 天 |
| Twilio 短信 | `twilio` | SID + Token + 号码 | ~$0.05–0.08/条 | 无 |

**推荐**：国内手机号 → `pushplus`（3 分钟搞定，微信直接收）；用 iPhone 且想要系统通知 → `bark`；
有群且想顺手同步给同事 → `wecom_bot`。

## 三步启用

### 1. 选一个渠道，拿凭证

- PushPlus：<https://www.pushplus.plus> 微信扫码登录 → 复制 token
- Server 酱：<https://sct.ftqq.com> → 复制 SendKey
- Bark：App Store 装 Bark → App 里显示的地址 `https://api.day.app/xxxxxx`，`xxxxxx` 就是 device_key
- 企业微信：群 → 添加机器人 → 复制 Webhook
- 钉钉：群 → 智能群助手 → 加机器人 → 复制 Webhook（安全设置选「加签」则把 secret 也填上）
- Telegram：找 @BotFather 建 bot 拿 token；给 bot 发条消息后访问
  `https://api.telegram.org/bot<token>/getUpdates` 拿 chat_id

### 2. 填 `config.json`

把对应渠道的 `enabled` 改成 `true`，填好字段，其它渠道保持 `false`：

```json
{
  "time": "09:00",
  "message": { "title": "每日任务提醒", "max_chars": 300 },
  "channels": [
    { "type": "pushplus", "enabled": true, "token": "你的token" }
  ]
}
```

### 3. 自检 + 注册计划任务

```powershell
python send_daily_tasks.py --check      # 看哪个渠道配置完整
python send_daily_tasks.py --dry-run    # 预览会发什么，不发
python send_daily_tasks.py              # 真发一次
powershell -ExecutionPolicy Bypass -File .\Install-ScheduledTask.ps1
```

改时间：`... -At 08:30`；卸载：`... -Uninstall`；改完 `config.json`/`tasks.txt` 不用重新注册。

## 清单怎么写

`tasks.txt` 一行一条，两种行都支持：

- **固定项**：原样每天出现，比如 `15号之前理力大物学完！最重要的`
- **带日期项**：以「月.日」开头，自动算倒计时、过期后自动不再出现，比如
  `12.15 18:00-20:00 电工` 会显示成 `12月15日 18：00-20：00 电工（还有 10 天）`

日期支持 `12.15`、`12/15`、`12-15`、`12月15日` 这几种写法；跨年会自动处理（12 月里写 `1.4` 算成明年 1 月 4 日）；
超过半年前的日期当作过期，直接跳过；当天到期的会标 `【今天】`；`#` 开头是注释。

## 两个可选参数

- `message.title_mode`：`summary`（默认）会把标题变成摘要，例如 `共 8 项｜电工10天 · 马原21天`，
  这样微信会话列表、手机通知预览那一行就能看到重点；改成 `fixed` 则固定用 `message.title`。
- `pushplus.channel`：`wechat`（默认，微信公众号）/ `app`（PushPlus App 的系统通知）/
  `wechat,app`（两边都发，会走 batchSend 接口）。

## 方案 B：云端定时（电脑关机也能发）

原理：把「什么时候发」交给 GitHub 的服务器，你电脑开不开机都不影响。

1. 新建一个 GitHub 仓库（public 免费即可），用网页 **Add file → Upload files** 把 `tasks.txt`、`send_daily_tasks.py`
   和 `.github/workflows/daily-tasks.yml` 传上去（直接拖文件夹进去会保留目录结构；本机没装 git 也没关系，网页上传即可）。
   `config.json` 已被 `.gitignore` 挡住，密钥不进仓库。
2. 仓库 Settings → Secrets and variables → Actions → New repository secret，按你用的渠道加一个：
   `PUSHPLUS_TOKEN` / `BARK_DEVICE_KEY` / `SERVERCHAN_SENDKEY` / `WECOM_WEBHOOK` /
   `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`。
3. 打开 Actions 标签页启用 workflow，点一次 **Run workflow** 验证能收到。
4. 之后每天自动跑；改任务就在 GitHub 网页或手机 App 里编辑 `tasks.txt`。

注意：

- workflow 里 `cron: "0 1 * * *"` 是 **UTC**，01:00 UTC = 北京时间 09:00。改时间按「北京时间 − 8 小时」算。
- GitHub 的定时任务在整点高峰**可能延迟几分钟到十几分钟**，不会准点秒发。
- 公共仓库 60 天没有任何提交，GitHub 会自动停掉 schedule；workflow 末尾留了「心跳提交」的可选步骤，打开就能长期无人维护。
- 云端在跑时别让本地计划任务也发同一条，否则收两份：本地保持不配置（现在就是），或
  `Install-ScheduledTask.ps1 -Uninstall` 卸载。

## 注意

- 方案 A（本机计划任务）在电脑关机时不执行；开机后会自动补跑一次（`StartWhenAvailable`），可能迟到但不丢。要完全不依赖电脑，用方案 B。
- 短信按条计费，`max_chars` 控制截断（默认 300 字）；推送渠道不受这个限制，发的是完整多行清单。
- 渠道失败不影响其它渠道，结果都写进 `logs/`。
- 想用 GitHub Actions 跑（电脑不开机也能发）：把 `send_daily_tasks.py` 和 `tasks.txt` 放进仓库，
  加一个 cron workflow，凭证放 Secrets 即可，脚本不用改。
