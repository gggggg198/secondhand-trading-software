# 小蓝鲸二手集市

Python 3.13、FastAPI 和 PostgreSQL 实现的校园二手交易应用。浏览器界面与服务端 API 同源。商品、收藏、预约、审核、统计和审计均从数据库读取。

## 本地运行

准备 Python 3.13、`uv` 和 PostgreSQL。为应用建立专用数据库，并为连接账号授予该数据库的建表权限。在 `code/` 目录复制 `.env.example` 为 `.env`，填写 `WHALE_DATABASE_URL`。连接串内的用户名和密码如含保留字符，应进行 URL 编码。

```powershell
Copy-Item .env.example .env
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
uv run --locked pytest -ra
uv build
```

Node.js 用于 JavaScript 语法检查。`uv build` 在 `dist/` 生成源码包与 wheel，wheel 包含迁移和网页静态资源。在测试终端设置 `WHALE_TEST_DATABASE_URL` 后运行 Pytest，测试账号须有建 schema 权限。测试创建并清理隔离 schema。缺少连接串时数据库用例会跳过。

公开查询压测也使用测试库，运行 `uv run --locked python tests/benchmark_catalog.py --output catalog-1000.jsonl` 可保存 1,000 条正式采样。按课程要求复测时，将应用、PostgreSQL 和客户端放在同一四核环境并记录内存限制。100 买家测试需要允许服务建立足够的 PostgreSQL 测试连接。
