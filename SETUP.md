> 需要更细的说明（通知方式、时区、渠道、排查、给同学用）看 [配置流程.md](配置流程.md)。

# 三步用起来（同学版）

不用装任何软件，全程浏览器。

## 1. 复制这个仓库

点页面右上角 **Use this template → Create a new repository**，
名字随意（比如 `my-task-reminder`），可以选 Private，然后 Create。

> 选 Private 更稳：你的任务清单只有自己看得到。私有仓库 Actions 每月免费 2000 分钟，这个任务每次几秒。

## 2. 填一个 token

1. 打开 <https://www.pushplus.plus>，微信扫码登录，完成实名认证
2. 左侧「一对一消息」页，复制那串 32 位的 token
3. 回到自己的仓库：**Settings → Secrets and variables → Actions → New repository secret**
4. Name 填 `PUSHPLUS_TOKEN`，Secret 粘贴 token，Add secret

## 3. 写自己的任务，跑一次验证

1. 点开 `tasks.txt`，右上角铅笔图标，把示例换成自己的任务，一行一条（写法见文件里的注释）
2. **Actions → daily-task-reminder → Run workflow**
3. 看到绿勾，微信「pushplus推送加」收到消息就成功了

之后每天北京时间 09:00 自动发。

## 想改时间

编辑 `.github/workflows/daily-tasks.yml` 里的 `cron`，**UTC = 北京时间 − 8 小时**：

| 想几点收 | 写法 |
| --- | --- |
| 08:00 | `0 0 * * *` |
| 09:00 | `0 1 * * *` |
| 09:07（避开整点高峰） | `7 1 * * *` |
| 21:00 | `0 13 * * *` |

## 想换渠道

`config.json` 的写法见 `config.example.json`，支持 PushPlus、Server 酱、Bark、企业微信、钉钉、
Telegram、邮件、阿里云短信、Twilio。云端只需要在 Secrets 里加对应的变量即可。
