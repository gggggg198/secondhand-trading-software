# 小蓝鲸二手集市 · 实验四

实验四在实验三的校园二手交易系统上检查预约流程，修复了面交时间换算溢出、地点长度缺少上限、过期任务计数不准确三个问题。后端使用 Python 3.13、FastAPI 和 PostgreSQL。

以下 PowerShell 命令都在含有 `pyproject.toml` 的项目目录中执行。从仓库根目录进入 `实验四/project/`，从课程提交包解压后的根目录进入 `project/`。

## 运行实验四测试

### 单元测试

安装 Python 3.13 和 uv 后，可以直接运行 [18 项面交约定测试](tests/test_delivery.py)。这些用例检查地点长度、未来 30 天的时间边界、时区换算与命令摘要，无需启动数据库或网页服务。

```powershell
uv sync --locked
uv run --locked pytest -q tests/test_delivery.py
```

### 集成测试与完整回归

准备独立的 PostgreSQL 测试库，测试账号需有创建 schema 的权限。将下面的示例连接串换成实际测试库地址。每个使用测试库的用例都会创建并清理自己的 schema。

```powershell
$env:WHALE_TEST_DATABASE_URL = 'postgresql://whale_test@127.0.0.1:5432/whale_test'
uv run --locked pytest -v tests/test_delivery_flow.py
uv run --locked pytest -ra
```

[两项集成测试](tests/test_delivery_flow.py) 分别验证非法预约被拒绝后能否正常预约并完成交付，以及过期任务是否只统计实际释放的预约。完整回归包含这两项、18 项单元测试和原有的 62 项测试，预期为 **82 passed**。

如果输出中出现 `SKIPPED`，先检查当前终端是否设置了 `WHALE_TEST_DATABASE_URL`。应用使用的 `WHALE_DATABASE_URL` 不会自动用于测试。百人并发预约用例需要足够的数据库连接，CI 将 `max_connections` 设为 160。

### 持续集成与分析材料

仓库根目录的 [CI 工作流](https://github.com/gggggg198/secondhand-trading-software/blob/lab4/.github/workflows/ci.yml) 在推送和拉取请求时触发。它在 Ubuntu 上安装锁定依赖，等待 PostgreSQL 17 就绪后运行完整回归。可在 [GitHub Actions](https://github.com/gggggg198/secondhand-trading-software/actions?query=branch%3Alab4) 查看每次运行结果。

课程提交包另附 `test/README.md`，说明如何复现覆盖率统计、静态分析、形式化验证和模糊测试。各工具的检测记录在 `analyze/` 下。

## 本地运行

为应用建立独立于测试库的 PostgreSQL 数据库，并给连接账号授予建表权限。首次运行时，在项目目录中复制配置模板。

```powershell
Copy-Item .env.example .env
```

在 `.env` 中填写 `WHALE_DATABASE_URL`。用户名和密码中的保留字符需要进行 URL 编码。保存后执行以下命令。

```powershell
uv sync --locked
uv run --locked --env-file .env whale-market migrate
uv run --locked --env-file .env whale-market init-admin market_admin
uv run --locked --env-file .env whale-market seed-demo
uv run --locked --env-file .env whale-market serve
```

首次运行 `init-admin` 时交互输入管理员密码。启动后打开 `http://127.0.0.1:8000/`，API 文档在 `/docs`，健康检查在 `/api/health`。可以用 `serve --port 8001` 切换本机端口。需要在其他机器访问时，使用 `serve --host 0.0.0.0 --ssl-certfile <证书文件> --ssl-keyfile <私钥文件>`，并通过 HTTPS 地址打开。

`seed-demo` 将八件带照片的模拟商品导入当前数据库，并在审计中记录“导入模拟商品”。重复运行会跳过已完成的导入，已预约或下架的示例保留原状态。如果使用 PowerShell 环境变量配置数据库，可在同一终端运行 `.\.venv\Scripts\whale-market.exe seed-demo`。服务运行期间也可导入，刷新集市即可查看。

用两个普通账号分别担任买家和卖家。卖家保存商品草稿、提交审核，管理员通过送审。买家查询并预约商品，卖家接受后，买家实际收到物品时勾选并确认交付。可在卖家工作台或管理端查看记录和统计。结果恢复入口使用当前浏览器标签页保存的原提交标记。

## 多图、卖家主页与还价

升级已有数据库时，先执行 `whale-market migrate`，再启动新版服务。迁移保留原有商品、图片顺序、预约和提交记录。

发布商品可上传最多 5 张商品图和 5 张详情或凭证图，每张支持不超过 5 MiB 的 JPEG 或 PNG。集市卡片及详情页可以左右翻看商品图。凭证图随商品送审，并在公开详情页中提供大图。

详情页和 `GET /api/sellers/{seller_id}` 提供卖家信用数据。现阶段返回实际成交笔数，置信度、成交率、好评率字段为 `null`，供后续评分规则和评价数据接入。

登录后从商品详情联系卖家。每件商品的每对买卖双方共用一个私聊会话，可从「消息」找回。提交还价时填写金额和面交约定，这笔还价会占用商品的预约名额。买家可以多次更新待接受的还价，旧报价保留在会话记录中。卖家拒绝、买家撤回或还价到期后，商品会重新开放预约。卖家接受最新报价时，预约按该价格记为成交，商品退出集市。

可在消息列表或聊天页删除会话。接口 `DELETE /api/conversations/{conversation_id}` 对当前登录的一方生效。收到新消息、新报价，或买家重新联系卖家后，会话可重新出现。已有预约可在「我的预约」查看和处理。

## 构建与验证

```powershell
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked python -m compileall -q src
node --check src/whale_market/web/app.js
node --check src/whale_market/web/views.js
uv build
```

Node.js 用于 JavaScript 语法检查。`uv build` 在 `dist/` 生成源码包与 wheel，wheel 包含迁移和网页静态资源。

公开查询压测也使用测试库。运行 `uv run --locked python tests/benchmark_catalog.py --output catalog-1000.jsonl` 可保存 1,000 条正式采样。复测实验三的性能指标时，将应用、PostgreSQL 和客户端放在同一四核环境并记录内存限制。
