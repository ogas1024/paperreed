# PaperReed

PaperReed 是一个可自托管的学术文献工作台。导入 PDF 或 arXiv 论文后，你可以对照中英文精读，在页边追问公式和实验细节，或把多篇论文放进同一项目，逐条核对回答引用的原文。

- **文献库**支持文件夹、标签、阅读状态和批量导入。PDF 保存后即可打开，解析和索引在后台进行。
- **阅读器**支持高亮、批注、双语对照与 Markdown 笔记。点击回答中的引文可以回到 PDF 原文。
- **研究项目**限定问答可用的文献范围，支持跨文献查证和项目笔记。
- **自托管**使用 PostgreSQL 和 pgvector，前端、API 与后台任务通过 Docker Compose 部署。未配置外部模型时仍可使用基础阅读和笔记功能。

远程解析、翻译、嵌入和问答可能将 PDF 或文献片段发送给所配置的服务商。处理未公开资料前，请确认相应的使用权限与服务配置。

## 首次部署

准备好 Docker、Compose v2 或更高版本和 OpenSSL。在仓库根目录执行以下命令，生成只允许当前用户读写的配置文件。已有 `.env` 时命令会停止，避免覆盖现有密钥。

```bash
(
  set -euC
  umask 077
  for name in POSTGRES_PASSWORD PAPERREED_DB_PASSWORD APP_MASTER_KEY APP_SESSION_SECRET; do
    value=$(openssl rand -hex 32)
    printf '%s=%s\n' "$name" "$value"
  done > .env
)
```

四项凭据应分别生成。可选模型参数与端口设置见 [.env.example](.env.example)。将配置安全保存在服务器上，避免把渲染后的 Compose 配置写入构建日志。

```bash
docker compose config --quiet
docker compose pull   # 或本地源码构建: docker compose --profile ops build
docker compose up -d --wait
docker compose run --rm ops admin bootstrap
```

最后一条命令会交互式询问管理员用户名和密码，仅在空实例上有效。Compose 固定使用生产模式，网页无法创建首个管理员。后续账号由管理员在后台创建。

默认只监听服务器的 `127.0.0.1:8000`。先检查 `/api/v1/health`，再配置 HTTPS 反向代理，保留原始 Host、传递 `X-Forwarded-For`/`X-Forwarded-Proto` 并关闭 SSE 缓冲。安全 Cookie 需要 HTTPS。数据库没有对外映射端口。

如需单机自动拉取 GHCR 镜像并带健康检查回滚，可使用 [deploy/update.sh](deploy/update.sh) 与 [deploy/paperreed-update.timer](deploy/paperreed-update.timer)。

## 数据与升级

数据库和资料分别保存在 Compose 的 `pgdata` 与 `appdata` 卷中。请保持项目名稳定，避免误接到空卷。定期执行以下命令，在宿主机的 `backups/` 目录生成备份。

```bash
docker compose run --rm ops backup create --output "/backup/paperreed-$(date +%Y%m%d-%H%M%S).tar.zst"
```

备份中含有私人文献、账号和笔记，应限制访问并加密保存。恢复到新实例时，先完成空库迁移，在创建管理员之前执行 `docker compose run --rm ops restore --input /backup/文件名.tar.zst --require-empty`。恢复后需重新配置模型密钥。

- `APP_MASTER_KEY` 保护已保存的模型凭据，请单独保管。直接更换会导致原有凭据无法解密。
- 更换 `APP_SESSION_SECRET` 并重建服务会使旧登录会话失效。
- PostgreSQL 初始化脚本只在新卷上执行。已有数据卷需要先备份，并在数据库内同步调整账号密码。仅修改环境文件不会更新已有数据库角色。
- 从旧版 `thesis` 实例迁移时，建议用旧版导出备份，再恢复到全新的 PaperReed 实例。验证完成前保留原实例和数据卷。

## 开发与评测

后端使用 Python 3.13 和 uv，前端使用 Node.js 和 pnpm。安装依赖后可通过 `uv run --directory backend paperreed --help` 查看命令。数据库测试会清空测试数据，务必将 `TEST_DATABASE_URL` 指向独立的测试实例。

快速启动带预置测试数据、无后效性（内存 tmpfs 数据库 + 临时数据目录，热重载最新代码，`Ctrl-C` 即彻底清理）的本地沙盒；每次启动会自动停掉并清理旧沙盒，避免残留实例：

```bash
mise run sandbox          # 替换旧沙盒并启动预置示例数据（默认账号 demo / demo123456）
mise run sandbox:empty    # 仅创建管理员账号的空白沙盒
mise run sandbox:offline  # 禁用 .env 外部模型模板的纯离线沙盒
mise run sandbox:stop     # 停止当前沙盒并彻底清理所有进程、容器与临时目录（同 sandbox:clean）
```

- [系统架构](docs/architecture.md) · [设计决策](docs/decisions.md) · [产品路线图](docs/roadmap.md) · [界面规范](DESIGN.md)
- [实验语料](datasets/README.md) · [开发题集](experiments/questions/llie-dev.jsonl) · [解析验证报告](spikes/pdf_parser_benchmark/REPORT.md)

## 许可证

PaperReed 采用 [GNU AGPL v3 或更高版本](LICENSE)（`AGPL-3.0-or-later`）。第三方依赖、引用论文与外部项目保留各自的许可和版权声明。
