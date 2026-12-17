# Helm 部署手册

本手册在单台开发机上从 Git 源码构建，使用独立 MySQL 8.4、全新的私有目录和数据卷。首次运行无需在线模型密钥。示例端口为 18081。

> 公开的是源码。默认网关只监听本机回环地址，单人模式下本机访问者拥有工作区操作权限。不得直接把网关转发到公网。多人共用机器时，请在首装时启用团队身份并为每位成员分配必要权限。

## 架构与依赖

| 组件 | 用途 | 持久化与端口 |
| --- | --- | --- |
| nginx | 浏览器入口，转发静态页和 API | 仅发布 `127.0.0.1:${HELM_PORT}` |
| frontend | Nginx 提供 HTML、CSS、JS 和示例 | 只读镜像，无宿主端口 |
| backend | Java 17 服务、工作流引擎、隔离 Python 函数、本地知识编码器 | 共享网关网络空间，Java 只监听容器回环。使用 `private_data` 卷 |
| mysql | MySQL 8.4 | 独立数据网络，使用 `mysql_data` 卷，无宿主端口 |
| migrate | 初始化、迁移和检查数据库 | 一次性进程。校验成功退出后才允许应用启动 |

目标环境为 macOS 或 Linux，使用 Linux 容器、Docker BuildKit、Docker Compose v2、Git 和 Python 3.12 以上版本。容器原生库选择器支持 Linux x86_64 和 ARM64。构建时需要访问基础镜像、系统软件源、Maven、Python 包源和 Hugging Face。构建会下载并按固定摘要校验 BGE 模型和分词器。运行本地知识检索不依赖外部模型服务。源码 ZIP 缺少 Git 提交信息，无法进行发布构建。

请从**未载入其他部署环境变量**的新终端开始。所有命令都使用仓库内的 `helm/` 目录作为当前目录。运行前检查该目录中没有会被 Compose 自动载入的个人 `.env`。

## 1. 从干净提交构建

从仓库根目录执行以下命令。先核对源码，再准备本地基础镜像。镜像标签会变化，正式复现时请保留首次生成的清单、镜像和平台信息。

```sh
cd helm
git status --short
docker compose version
docker compose -f compose.yaml config --quiet
docker compose -f compose.external.yaml config --quiet
python3 -B deploy/release.py --sources
python3 -B deploy/tests/test_first_install.py
```

`--sources` 只校验当前提交、布局及构建文件，不要求已存在镜像或发布清单。任何命令失败时先处理错误，勿继续执行后续步骤。

```sh
export DOCKER_BUILDKIT=1
python3 -B - <<'PY'
import subprocess, sys
sys.path.insert(0, "deploy")
from release import IMAGES
for name in ("nginx", "mysql", "maven", "jre", "python", "python_build"):
    subprocess.run(["docker", "pull", IMAGES[name]], check=True)
PY
python3 -B deploy/release.py --build
python3 -B deploy/release.py --strict
```

[构建脚本](../../deploy/release.py)从 Git 提交导出干净上下文，通过根目录 [.dockerignore](../../../.dockerignore) 限定构建输入。生成的本地镜像标签含镜像 ID 前缀。脚本核对应用镜像的修订、静态文件、后端 JAR、知识模型与编码器，并将清单写入 `helm/deploy/release.json`。该文件含本机镜像信息，已排除在 Git 外。不要把清单或私有目录提交到仓库。

`--strict` 会启动短时的无网络容器读取镜像内容，不操作业务数据库。构建过程跳过 Maven 测试，不能据此判定产品功能已验收。每次重建前归档仍在使用的旧清单和镜像，便于回退。若使用已重命名的基础镜像，可用 `HELM_NGINX_IMAGE`、`HELM_MYSQL_IMAGE`、`HELM_MAVEN_IMAGE`、`HELM_JRE_IMAGE`、`HELM_PYTHON_IMAGE`、`HELM_PYTHON_BUILD_IMAGE` 指定已获信任、可在本机核验的镜像引用。

## 2. 只为新实例准备一次配置

选择独立项目名、未占用端口和仓库外尚不存在的绝对路径。已有环境请跳到“日常停启与恢复”。

```sh
export COMPOSE_PROJECT_NAME=helm_demo
export HELM_PORT=18081
export HELM_PRIVATE_DIR="$HOME/.local/share/helm-demo"
python3 -B deploy/prepare.py --from-release
```

如需团队模式，将最后一行替换为 `python3 -B deploy/prepare.py --from-release --team`。不要连续执行两次。脚本拒绝复用已有配置目录、同名容器或卷，先核对端口、四个运行镜像与清单，再生成以下内容。

| 私有目录下的路径 | 用途 |
| --- | --- |
| `env` 和 `release.json` | 本机启动参数与当前版本记录。仅加载自己创建并确认过的 shell 配置 |
| `mysql/` | MySQL 首次初始化材料，包括独立服务账号 |
| `migrate/`、`serving/`、`verify/` | 建表、业务读写、只读核验三个角色的配置。配套保存数据库代次和 `vault.key` |
| `serving/model.json`、`serving/sources.json` | 模型和业务来源。默认没有可用凭据 |
| `serving/team` | 团队模式的首个管理员密钥。仅在创建团队时使用，不能通过重写文件重置已创建的身份 |
| `input/` | 旧库迁移专用。全新实例保持为空 |

私有根目录权限为 0700。容器以不同 UID 运行，挂载目录中的配置文件按只读方式提供。不要放宽私有根权限、将私有目录置于静态文件目录或在终端历史、截图、工单中展示配置内容。数据库凭据和加密密钥仅应出现在受控的私有文件中。

## 3. 初始化空库并启动

```sh
. "$HELM_PRIVATE_DIR/env"
docker compose config --quiet
docker compose up -d --no-build mysql
docker compose run --rm -e MODEL_UI_DB_JOB=init migrate
```

检查输出中的 `ok` 为 true、`mode` 为 `frozen`、`businessWrite` 为 false。初始化只建立结构，数据库此时尚未开放业务写入。若要接管旧 SQLite，在这里停止，先按下文的迁移边界处理。

**仅空库新装**继续执行下面的激活命令。启动失败后先诊断数据库状态，不要反复初始化。

```sh
docker compose run --rm -e MODEL_UI_DB_JOB=activate migrate
docker compose up -d --no-build
python3 -B deploy/wait-ready.py --role serving
docker compose ps -a
docker compose port nginx 8080
```

检查四个常驻服务健康、`migrate` 退出码为 0、网关输出 `127.0.0.1:18081`。容器短时处于 starting 可等待下一次健康检查。若改用其他端口，请同步替换下面链接中的端口。

## 4. 验证业务与持久化

1. 打开[工作流管理](http://127.0.0.1:18081/practice/model-ui/workflows.html)和[健康接口](http://127.0.0.1:18081/api/model-ui/v1/health)。团队模式先到[团队成员](http://127.0.0.1:18081/practice/model-ui/team.html)用管理员密钥创建测试成员，授予所需工作流和知识库的查看、编辑及调试权限。新建资源需要相应的全范围权限。
2. 新建工作流，选择「公告字数检查」作为起始画布。保存并试运行一条简短文本。到执行日志按请求编号检索，核对结束节点的输出和经过的连线。此样例不需要模型密钥。
3. 建一个测试知识库，添加一条 FAQ，等索引就绪后执行试检索。核对结果引用的条目及来源。
4. 在新建的演练实例中，按下节停启后回查同一请求和 FAQ。只有两者均能读回才证明本次持久化检查通过。

## 5. 配置模型和外部调用

默认 Compose 将 `HELM_ALLOWED_ORIGINS` 设为空，模型、MCP 与 HTTP API 出站均受限制。只授权需要访问的来源。以下操作只在需要真实调用时进行，会把相应的输入发送到选定服务，可能产生费用。

### 选择模型配置的维护方式

默认将初始模型文件只读挂载到容器。需要管理员在「资源中心 → 模型配置」维护模型时，在本机私有环境文件设置 `export HELM_EDITABLE_MODELS=1`，确认出站范围后按下文重新加载并应用。团队模式要求管理员具有全部模型的管理范围，单人模式仅限受信任的回环访问。

- 开启后，若持久卷中还没有 `/var/lib/helm/model.json`，先读取原挂载。第一次在页面保存时才将合并配置原子写入卷中，文件权限为 0600。之后以该副本为准，重启继续使用。损坏、符号链接或权限过宽时不回退到旧密钥。
- API 只返回密钥来源和是否配置。现有密钥不会回显。不选择更换或清除就保留原值。该文件是权限隔离的明文文件，私有卷和备份都需要同等保护。安装目录和配置目录不能作为静态网站根目录。
- 关闭开关后会重新使用只读挂载，可能恢复挂载中已过时的配置。切换前先核对新旧文件，用部署者的私有配置流程同步轮换后的密钥。环境变量配置的密钥仍优先，页面禁止改写。
- 新接入以 Qwen 百炼北京公共兼容地址、DeepSeek 官方与 OpenAI 官方为默认服务。Qwen 可在私有文件预置北京工作空间专属地址。密钥必须与地域匹配。其他自定义端点只由部署者维护，网页不能修改端点或代理。
- 工具轮 SSE 和正文候选复核为互相独立的开关，默认都关闭。复核可能产生一次额外计费。开关参与模型指纹，先评估现有发布版本、待审批和挂起任务对模型配置的绑定。

### 应用部署者配置

1. 参照[模型配置模板](../../backend/deploy/model.example.json)，在受保护的编辑器内更新私有 `serving/model.json`。替换模型占位名，填入对应服务的密钥。默认模型采用 `供应商/模型名`，必须出现在该供应商的 `models` 中。直连用 `proxy_url` 的 JSON 空值 `null`。容器内的 `127.0.0.1` 指向容器网络空间。需要代理时使用容器可达地址。编辑后恢复配置文件原来的只读权限。
2. 编辑私有 `env` 中的 `HELM_ALLOWED_ORIGINS` 那一行。格式为逗号分隔的协议、主机与可选端口，例如只使用 DeepSeek 时填 `export HELM_ALLOWED_ORIGINS=https://api.deepseek.com`。OpenAI 的来源示例为 `https://api.openai.com`。Qwen 北京公共入口为 `https://dashscope.aliyuncs.com`，专属地址按实际主机单独允许。省略 URL 路径、查询参数和用户凭据。使用代理时还需单独授权代理来源。MCP 和 HTTP 接口也需逐一授权目标来源。
3. 确认没有在途业务后，重新加载环境并应用配置。

```sh
. "$HELM_PRIVATE_DIR/env"
docker compose up -d --no-build --no-deps --force-recreate backend
python3 -B deploy/wait-ready.py --role serving
```

用非敏感的测试输入核对模型节点、工具调用及结束节点。请勿把密钥写进节点、提示词或工作流导出文件。日志中的参数与业务结果也可能需要脱敏。

## 日常停启与恢复

新终端先进入相同检出的 `helm/` 目录并加载实例配置。启动已有实例不再执行 `prepare`、`init` 或 `activate`。

```sh
. "$HOME/.local/share/helm-demo/env"
docker compose ps -a
docker compose up -d --no-build
python3 -B deploy/wait-ready.py --role serving
```

- 停机前先停止新请求并等待在途任务结束。临时停机用 `docker compose stop`。要移除该实例容器并保留命名卷时才用 `docker compose down`。不要附加 `-v`。
- 制作恢复副本时，配套保存一致的数据库数据、`private_data`、私有目录、源码版本及匹配镜像。密钥材料单独加密保管。在隔离项目恢复并核对请求、知识内容和受保护资源，切勿直接在唯一副本上试验。
- 数据卷已有内容时，修改首装脚本或重新生成密码无法同步更换数据库内已建立的账户。密钥或数据库代次不匹配时立即停写，先找回原先配对的材料。
- 移动源码目录后，核对私有 `env` 中的 `COMPOSE_FILE` 路径和挂载路径。浏览器出现 403 时检查回环 Host 和同源地址，不要关闭来源校验。遇到 502 或健康检查失败，先看 `docker compose ps -a` 与本机 `docker compose logs --tail=50 migrate backend nginx`，对外分享前做脱敏。

## 仅升级应用

[应用切换脚本](../../deploy/switch.py)用于本机 Compose 自带的 MySQL，要求库结构、MySQL 和网关镜像不变。基于原检出升级到已审核的新源码，在未加载旧实例配置的构建终端按第 1 节重新构建并保留原镜像。沿用已验证的基础镜像摘要，先通过独立环境回归。

在部署终端中加载**旧实例**配置，执行只读预检。

```sh
. "$HOME/.local/share/helm-demo/env"
python3 -B deploy/switch.py
```

预检核对原镜像、健康、静态资源、写入角色和队列。存在在途请求、质量作业或待审批时暂停。若预检通过，先确认新清单中的 `sourceCommit` 对应已批准版本，再显式运行 `python3 -B deploy/switch.py --apply <已批准的完整提交号>`。需要保护指定实验时，对预检和切换都提供 `--experiment` 与 `--bps` 参数，比例单位为万分之一。受团队身份保护的接口须另行通过授权方式复核。

升级会短暂中断应用。成功后重新加载私有 `env` 再核验业务。切换失败时脚本尝试恢复原应用镜像，不回退数据库。若恢复也失败，立即保持停写，核对原镜像 ID、数据库状态和写入锁，再使用原版本配置恢复。数据库已经接收新写入时，不得直接覆盖成旧库。

## 迁移和外置 MySQL 的边界

- 迁移旧 SQLite 需在隔离环境核对版本和数据完整性，使用[交接脚本](../../deploy/handoff.py)执行停写、封存，在冻结状态中导入并对账，检查未决外部回执与只读验证结果后方可切换。只复制数据库文件不能证明安全交接。首笔新业务写入后必须在当前库前向恢复。
- 外置实例使用 [compose.external.yaml](../../compose.external.yaml)，不创建本地 MySQL 服务。独立准备数据库、三个角色与私有挂载目录，不使用本机首装的 `--from-release` 档案。所有角色均需配置 `sslMode` 为 `VERIFY_IDENTITY`，并使用与证书一致的主机名。自建 CA 需提供容器内可读的 PKCS12 信任库与对应的私有配置。参考[数据库连接校验](../../backend/src/main/java/local/modelui/MySqlSettings.java)和[隔离测试](../../backend/tests/mysql_external.py)。
- 表结构升级、跨主机迁移、数据库版本变更及对外服务需要单独的变更方案与恢复演练。本手册不自动执行这些操作。
