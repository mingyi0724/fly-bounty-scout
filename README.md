# fly-bounty-scout

Bounty Scout 是面向 Fly.io Hack-mas 的个人悬赏助手。它在 Fly Sprite 上使用 GitHub connector 搜索开放的悬赏 issue，按近期活跃度排序，每天生成一份 Markdown 日报。深色网页可以直接打开原 issue，也可以下载日报。悬赏金额、认领状态和付款条件仍需到原帖核实。

只需 Python 3.10 或更高版本，运行和单元测试均使用标准库。

## 先用假数据体验

在项目目录运行以下命令。前两条完全离线，最后一条只启动本地 HTTP 服务。

```sh
python3 -m unittest
python3 scout.py --demo
python3 scout.py --serve
```

打开 [http://localhost:8080](http://localhost:8080)，用 Ctrl+C 停止。示例和真实扫描都会替换**当前工作目录**的 `report.md`。需要保留已有日报时，请先备份或在临时目录运行示例。

## 扫描 GitHub

```sh
# 扫描一次，将同一份 Markdown 打印到终端并写入 report.md
python3 scout.py

# 只看最近 14 天有更新、带 bounty 标签的 Python 项目
python3 scout.py --query 'is:public label:bounty language:python' --max-age-days 14

# 只读展示当前目录的日报，修改端口
PORT=9090 python3 scout.py --serve

# 启动网页，并在后台立即扫描，之后每 24 小时自动刷新
python3 scout.py --serve --daily
```

| 配置 | 行为 |
| --- | --- |
| `GITHUB_API_BASE` | 可选。部署平台网关基址（连接器授权后平台给出），凭证由网关注入，应用不持有任何凭证；未设置时直连官方 API 匿名访问。 |
| `--query` / `BOUNTY_QUERY` | 命令行优先。默认 `is:public label:bounty`，自动附加 `is:issue is:open`。替换查询时需自行保留想要的标签和可见性条件。 |
| `--max-age-days` | 默认 30。按更新时刻计算，恰好达到天数上限仍保留。 |
| `PORT` | 默认 8080，监听 `0.0.0.0`。网页没有内置登录功能，请限制访问范围。 |

`--serve` 单独运行时不会访问 GitHub。每次刷新页面都会读取最新文件，首次扫描前会显示引导。仅提供 `/` 和 `/report.md`。搜索失败会保留上一次成功的日报，单次任务以非零状态退出。开启 `--daily` 时，失败后等待 1 小时再试。

## 在 Fly Sprite 上运行

### 1. 创建 Sprite

先在本机按 [Sprites 官方文档](https://docs.sprites.dev/) 配置 `sprite` CLI，确认登录的是参赛用的 Fly 组织。在本机项目根目录执行以下命令。

```sh
sprite login
sprite create bounty-scout
```

### 2. 授权 GitHub connector

在 Sprites 的连接器授权入口选择 **GitHub**，按照 GitHub 授权页提示授予读取目标公开仓库和 issue 所需的权限。把连接器的 Name prefix 设为 `bounty-scout`，只有名字以它开头的 Sprite 能用。授权后平台给出网关基址，形如 `http://sprite.internal/v1/gateway/github/<connector-id>`，运行时设为环境变量 `GITHUB_API_BASE`，凭证由网关注入，Sprite 内不存任何密钥。

授权后新开一个 Sprite 执行会话。下面的检查只报告变量是否存在，不输出变量值。

```sh
sprite exec -s bounty-scout -- sh -c 'curl -s "$GITHUB_API_BASE/rate_limit" | head -c 200'
```

能返回 rate_limit JSON 说明连接器网关通了。切勿将凭证粘贴进命令、源码、日报或日志。

### 3. 传入项目并运行

从本机项目根目录传入运行文件、示例和测试。显式列出文件可以避免上传本地日报、环境配置和 Git 历史。

```sh
tar -cf - scout.py bounty.py github_api.py web.py dashboard.html examples/demo.json tests/*.py \
  | sprite exec -s bounty-scout -- sh -c 'mkdir -p "$HOME/fly-bounty-scout" && tar -xf - -C "$HOME/fly-bounty-scout"'
sprite console -s bounty-scout
```

进入 Sprite 后先跑单元测试，然后检查连接器并生成第一份真实日报。

```sh
cd "$HOME/fly-bounty-scout"
python3 --version
python3 -m unittest
GITHUB_API_BASE="$GITHUB_API_BASE" python3 scout.py
```

如果已有日报，运行 `python3 scout.py --serve` 即可浏览。需要进程持续定时扫描时，在 Sprite 内用以下命令替代只读服务。使用 Sprite 的受保护访问入口查看 8080 端口，避免公开可能含私有仓库信息的日报。

```sh
cd "$HOME/fly-bounty-scout"
PORT=8080 python3 scout.py --serve --daily
```

### 4. 每天定时执行

`--serve --daily` 依赖进程持续运行。Sprite 休眠或进程停止时，进程内定时器无法唤醒它。需要固定时刻运行时，可改用只读服务，加上外部调度器每天调用一次 `sprite exec`。例如，在已登录 Sprites 且 `sprite` 可在 PATH 找到的常开主机上，将下行放入 crontab，每天按该主机时区 09:00 触发，扫描和文件写入都在 Sprite 内进行。

```cron
0 9 * * * sprite exec -s bounty-scout -- sh -c 'cd "$HOME/fly-bounty-scout" && GITHUB_API_BASE="$GITHUB_API_BASE" python3 scout.py > /dev/null'
```

## 架构与打分

- `github_api.py` 用 `urllib.request` 调用 GitHub Search API 的 `/search/issues`，按更新时间倒序取前 50 条。先排除 PR、已关闭和过旧的 issue，再对每个不同仓库请求一次 `/repos/{owner}/{repo}`。一轮最多 51 次 API 请求。搜索不完整或命中数超过窗口时，日报会提示。
- `bounty.py` 提供纯函数完成解析、时间过滤、评分、排序和 Markdown 渲染。所有时间按 UTC 处理，评分时刻由调用方传入。
- `scout.py` 负责命令行参数、定时运行和文件保存。先写同目录临时文件，再原子替换 `report.md`，避免读到半份日报。
- `web.py` 用 `ThreadingHTTPServer` 读取生成的 Markdown 表格。`dashboard.html` 内嵌样式，无外部脚本和字体。只为合法的 GitHub issue 地址生成链接，其他内容按文本转义。

总分为下列三项之和，最后四舍五入到整数分（恰好半分时取偶数）。同分时优先展示更新更近的 issue，再按链接升序排列。

| 维度 | 上限 | 算法 |
| --- | ---: | --- |
| Issue 更新时间 | 50 | 刚更新得满分，随距离上次更新的时间线性递减，到筛选天数上限为 0。 |
| 仓库活跃度 | 30 | 用仓库最近推送时间 `pushed_at` 估计。刚推送得满分，之后每天减 1 分，最低为 0。缺失时保留 issue，计 0 分并提示。 |
| 讨论热度 | 20 | 每条评论 2 分，10 条封顶。 |

## 示例日报

以下内容由 `python3 scout.py --demo` 使用 [examples/demo.json](examples/demo.json) 生成。样例有 4 条 issue，其中 1 条因超过 30 天未更新被过滤。

```markdown
# Bounty Scout · 2026-12-20

09:00 UTC · 近 30 天更新 · 3 条悬赏 · 2 个仓库

> 离线示例，仓库和 issue 均为虚构。

| 排名 | Issue | 仓库 | 分数 | 评论 | 更新时间 (UTC) | 标签 |
| ---: | --- | --- | ---: | ---: | --- | --- |
| 1 | [Fix retries after a dropped connection](https://github.com/scout-demo/orbit/issues/41) | scout-demo/orbit | 99 | 12 | 2026-12-20 | bounty · bug |
| 2 | [Support offline map tiles](https://github.com/scout-demo/atlas/issues/72) | scout-demo/atlas | 84 | 7 | 2026-12-17 | bounty · enhancement |
| 3 | [Add a progress indicator to the CLI](https://github.com/scout-demo/orbit/issues/33) | scout-demo/orbit | 73 | 2 | 2026-12-14 | bounty · good first issue |
```

## 验证

```sh
# 纯离线，不访问 GitHub，也不监听端口
python3 -m unittest

# 独立的本地 HTTP 验证，需要 curl 和空闲端口
python3 tests/smoke.py
```

第二条命令会在临时目录生成示例、启动 `--serve`，用 curl 检查首页返回 200 和 3 条悬赏、下载内容与日报一致、访问源码返回 404，最后停止服务。端口已占用时可运行 `PORT=9090 python3 tests/smoke.py`。

## 许可证

[MIT](LICENSE)
