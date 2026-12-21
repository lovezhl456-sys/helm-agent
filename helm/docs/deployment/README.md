# Helm 部署手册

本文面向单机 Docker 部署。首装示例使用独立 MySQL 8.4 和本机端口 18081。首次验收可以离线跑样例工作流，无需模型密钥。

| 你要做的事 | 从哪里开始 | 什么时候停下 |
| --- | --- | --- |
| 新建一套空实例 | 按第 1 至 4 节顺序执行 | 已有同名项目、卷或私有目录时重新核对目标 |
| 启动或更新已有实例 | [日常停启与恢复](#日常停启与恢复) 或 [仅升级应用](#仅升级应用) | 找不到原来的配置、卷或镜像时先查明原因 |
| 接入已有 MySQL 服务 | [外置 MySQL](#外置-mysql) | 若目标库已含业务数据，先核对结构和代次 |
| 迁入旧 SQLite 数据 | [旧库交接](#旧库交接) | 第 3 节完成 `init` 后保持冻结，先迁移、对账和只读验证 |
| 网页保存后模型没有按预期变更 | [判断当前读取的模型配置](#判断当前读取的模型配置) | 确认来源后再轮换密钥或修改代理 |

> 公开的是源码。默认网关只监听本机回环地址，单人模式下本机访问者拥有工作区操作权限。不得直接把网关转发到公网。多人共用机器时，请在首装时启用团队身份并为每位成员分配必要权限。

## 架构与依赖

| 组件 | 用途 | 持久化与端口 |
| --- | --- | --- |
| nginx | 浏览器入口，转发静态页和 API | 仅发布 `127.0.0.1:${HELM_PORT}` |
| frontend | Nginx 提供 HTML、CSS、JS 和示例 | 只读镜像，无宿主端口 |
| backend | Java 21 主服务、工作流引擎、隔离 Python 函数、本地知识编码器 | 共享网关网络空间，主服务监听容器内 `127.0.0.1:18080`。使用 `private_data` 卷 |
| mysql | MySQL 8.4 | 独立数据网络，使用 `mysql_data` 卷，无宿主端口 |
| migrate | 初始化、迁移和检查数据库 | 一次性进程。校验成功退出后才允许应用启动 |

默认有四个常驻服务和一个一次性检查作业。[网关](../../deploy/gateway.conf)把 `/practice/model-ui/` 交给前端，将 `/api/model-ui/v1/` 转给后端。容器端口 8080 映射到宿主 `HELM_PORT`，未设置时为 18080。外置数据库部署少一个常驻服务。

- **宿主机**使用 macOS 或 Linux，准备 Linux 容器、Docker BuildKit、Docker Compose v2、Git 和 Python 3.12 或更高版本。原生库支持 Linux x86_64 和 ARM64。请使用 Git 检出，源码 ZIP 缺少发布构建需要的提交记录。
- **容器内**按 [pom.xml](../../backend/pom.xml) 构建 Java 21 主服务。[后端镜像](../../deploy/backend.Dockerfile)只对调用 Python 的 Jep 函数 worker 使用 `javac --release 17`。两者均用镜像中的 Java 21 运行。Docker 构建无需宿主机安装 JDK 或 Maven。
- **构建网络**需能访问基础镜像、系统软件源、Maven、Python 包源和 Hugging Face。构建按固定摘要校验 BGE 模型和分词器。运行本地知识检索无需调用外部模型。

请从**未载入其他部署环境变量**的新终端开始。第 1 节先从仓库根目录进入 `helm/`，后续命令均在该目录执行。运行前检查该目录中没有会被 Compose 自动载入的个人 `.env`。

## 1. 从干净提交构建

从仓库根目录执行以下命令。先核对源码，再准备本地基础镜像。镜像标签会变化，正式复现时请保留首次生成的清单、镜像和平台信息。

```sh
cd helm
git status --short
docker compose version
docker compose -f compose.yaml config --quiet
docker compose -f compose.external.yaml config --quiet
python3 -B deploy/release.py --sources
python3 -B -m unittest discover -s deploy/tests
```

`--sources` 核对 Git 提交、目录布局及构建输入，无需本地镜像或清单。单测核对前端资源、接口文档、验收命令与首装脚本，首装测试使用 Docker 替身。任何命令失败时先处理错误，勿继续执行后续步骤。

以下拉取命令用于**首次构建**。可通过 `HELM_NGINX_IMAGE`、`HELM_MYSQL_IMAGE`、`HELM_MAVEN_IMAGE`、`HELM_JRE_IMAGE`、`HELM_PYTHON_IMAGE`、`HELM_PYTHON_BUILD_IMAGE` 指向受信任的仓库与固定摘要。若基础镜像已按指定引用预置在本机，可跳过拉取。首装时 nginx 和 mysql 必须可按仓库摘要引用。

```sh
export DOCKER_BUILDKIT=1
python3 -B - <<'PY'
import os
import subprocess
import sys
sys.path.insert(0, "deploy")
from release import IMAGES
for name in ("nginx", "mysql", "maven", "jre", "python", "python_build"):
    ref = os.environ.get(f"HELM_{name.upper()}_IMAGE", IMAGES[name])
    subprocess.run(["docker", "pull", ref], check=True)
PY
```

确认基础镜像可用，再构建和核对应用镜像。

```sh
python3 -B deploy/release.py --build
python3 -B deploy/release.py --strict
```

[构建脚本](../../deploy/release.py)从 Git 提交导出干净上下文，通过根目录 [.dockerignore](../../../.dockerignore) 限定构建输入。生成的本地镜像标签含镜像 ID 前缀。脚本核对应用镜像的修订、静态文件、后端 JAR、知识模型与编码器，并将清单写入 `helm/deploy/release.json`。该文件含本机镜像信息，已排除在 Git 外。不要把清单或私有目录提交到仓库。

`--strict` 会启动短时的无网络容器读取镜像内容，检查提交、构建输入、应用镜像 ID 和载荷。它不操作业务数据库。构建过程跳过 Maven 测试，另见[验证指南](../verification.md)。每次重建前保留仍在使用的旧清单和镜像，便于回退。

### 目录调整后确认镜像内容

[前端镜像](../../deploy/frontend.Dockerfile)保留页面地址与资源子目录。[后端镜像](../../deploy/backend.Dockerfile)仍构建一份服务包。移动文件后如果提示「构建输入被 .dockerignore 排除」，请对照[模块架构](../architecture.md)核对目标目录和文件类型，按需补充精确的构建规则，避免把配置或测试目录一起打包。在 `helm/` 执行 `python3 -B deploy/check-layout.py --require-tracked`，确认新文件已加入 Git 索引。提交后再按本节重建和核验镜像。

## 2. 只为新实例准备一次配置

选择独立项目名、未占用端口和仓库外尚不存在的绝对路径。已有环境请跳到[日常停启与恢复](#日常停启与恢复)。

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

等待脚本默认最多等 90 秒。读写实例要求 `readReady=true`、`writeReady=true`，只读核验要求前者为真、后者为假。团队模式下未登录只能看到受保护的摘要，仍需登录做下一节验收。

检查四个常驻服务健康、`migrate` 退出码为 0、网关输出 `127.0.0.1:18081`。容器短时处于 starting 可等待下一次健康检查。若改用其他端口，请同步替换下面链接中的端口。

## 4. 验证业务与持久化

1. 打开[工作流管理](http://127.0.0.1:18081/practice/model-ui/workflows.html)和[健康接口](http://127.0.0.1:18081/api/model-ui/v1/health)。团队模式先到[团队成员](http://127.0.0.1:18081/practice/model-ui/team.html)用管理员密钥创建测试成员，授予所需工作流和知识库的查看、编辑及调试权限。新建资源需要相应的全范围权限。
2. 按[使用指南](../user-guide.md)创建「退款申请核验」工作流副本，在「试运行」选择「后端执行」。用样例订单 A1024 走完人工复核，再用 Z9999 走未匹配分支。到执行日志按两个请求 ID 检索，核对结束节点和经过的连线。浏览器本地回放无法验证数据库写入。
3. 建一个测试知识库，添加一条 FAQ，等索引就绪后执行试检索。核对命中的条目与来源。
4. 在新建的演练实例中，按[日常停启与恢复](#日常停启与恢复)停启服务，再回查同一批请求和 FAQ。只有两者均能读回才算通过本次持久化检查。

部署新前端后，另外打开「运行监控 → 执行日志」，在一条已完成的测试请求上展开运行画布。再打开「会话记录」。这两处会按需加载额外脚本，可用来发现只在子路径挂载或部分资源缺失时才出现的错误。打开历史记录无需再次发起业务调用。

## 5. 配置模型和外部调用

默认 `HELM_ALLOWED_ORIGINS` 为空。使用真实模型、MCP 或 HTTP API 前，只授权必要的目标来源。实际调用会把相应输入发送到选定服务，可能产生费用。

### 判断当前读取的模型配置

下表适用于[默认 Compose 服务定义](../../deploy/application.yaml)的读写角色。运行中容器的 `MODEL_UI_EDITABLE_MODELS` 来自部署变量 `HELM_EDITABLE_MODELS`，默认值为 `0`。

| 开关 | 卷中 `/var/lib/helm/model.json` | 下次读取的来源 | 修改宿主 `serving/model.json` 是否生效 |
| --- | --- | --- | --- |
| `0` | 任意 | 只读挂载 `/run/secrets/model.json` | 是。网页只读 |
| `1` | 不存在 | 同一只读挂载 | 是，直到网页首次成功保存 |
| `1` | 存在且有效 | `private_data` 卷中的副本 | 否。重启和重新创建容器都会保留该副本 |
| `1` | 损坏、权限过宽或是符号链接 | 报错，拒绝读取旧密钥 | 否。先排查副本与权限 |

加载对应实例的私有 `env` 后，用以下命令核对**运行中**的开关和文件状态。命令只检查文件元数据，不读取密钥。若提示权限错误，请先核对卷和服务用户。

```sh
docker compose exec -T --user 10001:10001 backend python -I -B - <<'PYTHON'
import os
from pathlib import Path
import stat

print("MODEL_UI_EDITABLE_MODELS =", os.getenv("MODEL_UI_EDITABLE_MODELS", "0"))
try:
    mode = Path("/var/lib/helm/model.json").lstat().st_mode
except FileNotFoundError:
    print("卷内副本不存在")
else:
    print("普通文件 =", stat.S_ISREG(mode), "权限 =", oct(stat.S_IMODE(mode)))
PYTHON
```

- [读取逻辑](../../backend/src/main/java/local/modelui/integration/model/ProvidersConfig.java)按上表选择配置文件。供应商密钥还有单独的优先级。若容器显式注入了 `MODEL_UI_<供应商大写名>_API_KEY`，该值优先于文件，空值也算覆盖。网页无法替换或清除该值。默认 Compose 不转发宿主机上的这些变量。
- [模型配置接口](../../backend/src/main/java/local/modelui/integration/model/ModelSettings.java)返回的 `keySource` 区分 `environment`、`file`、`none`，其中 `file` 不能区分挂载和卷内副本。页面不回显原密钥。网页保存会将合并后的配置原子写入卷，文件为 0600 的明文。私有卷及其恢复副本都应按密钥材料保护。
- 若关闭网页编辑，服务会重新使用挂载。再次开启时仍会读取已有副本。切换维护方式前先在受控环境核对两处的端点、代理、模型和密钥。只更新原挂载可能让过期的配置在下次切换时重新生效。

### 选择维护方式并应用

第 1、2 项任选一种，再执行第 3、4 项。

1. **部署者维护**时保持 `HELM_EDITABLE_MODELS=0`。参照[模板](../../backend/deploy/model.example.json)在安全编辑器中维护私有目录的 `serving/model.json`，编辑后恢复原来的只读权限。替换模型占位名，默认模型采用 `供应商/模型名`，且模型名必须在该供应商的 `models` 中。直连将 `proxy_url` 设为 JSON 空值 `null`。容器的 `127.0.0.1` 指向容器网络空间，代理需使用容器可达的地址。
2. **网页维护**时在私有 `env` 新增或更新 `export HELM_EDITABLE_MODELS=1`。应用设置后打开「资源中心 → 模型配置」。团队模式需具备全部模型的管理权限。旧版单模型配置、只读核验或维护期无法在线改写。出现 `MODEL_SETTINGS_CONFLICT` 时重新加载页面，核对最新配置后再保存。
3. **两种方式都要设置出站范围**。修改私有 `env` 中的 `HELM_ALLOWED_ORIGINS`，例如 `export HELM_ALLOWED_ORIGINS=https://api.deepseek.com`。多个来源用逗号分隔，只写协议、主机与可选端口，省略路径、查询和凭据。OpenAI 官方来源为 `https://api.openai.com`，Qwen 北京公共来源为 `https://dashscope.aliyuncs.com`。北京工作空间专属地址由部署者预置并单独允许，密钥须匹配地域。代理、MCP 和 HTTP API 也需分别授权。
4. **仅在变更部署环境时重建后端容器**。确认实例和目录无误、在途任务结束后执行下列命令。网页正常保存不需要这个步骤。

```sh
. "$HELM_PRIVATE_DIR/env"
docker compose up -d --no-build --no-deps --force-recreate backend
python3 -B deploy/wait-ready.py --role serving
```

页面无法修改端点和代理。网页可管理 Qwen 北京公共入口、预置的北京工作空间入口、DeepSeek 和 OpenAI 官方端点。其他自定义端点对应的供应商配置只读。若网页已保存过，部署者需要更改端点或代理，请先核对并同步配置，再切回部署者维护，保持 `HELM_EDITABLE_MODELS=0`。不要通过删除卷来重置配置。

工具轮 SSE（`stream_tools`）和正文候选复核（`verify_text_tools`）相互独立，默认关闭。复核可能产生额外请求。两个开关都参与模型指纹，先评估对已发布版本、待审批和挂起任务的影响。配置保存后，用非敏感输入实际核对模型节点、工具调用及结束节点。请勿把密钥写进节点、提示词或工作流导出文件，分享日志前脱敏。

## 日常停启与恢复

新终端先进入与当前实例匹配的 `helm/` 目录。以下路径沿用首装示例，请替换为对应实例的私有目录。仅加载自己创建并核对过的 shell 配置。

```sh
. "$HOME/.local/share/helm-demo/env"
docker compose config --quiet
docker compose ps -a
docker compose config --volumes
```

对照私有 `env` 核对项目名、`COMPOSE_FILE` 绝对路径、端口和挂载。上面的卷清单只表示配置声明。若实例曾经移除容器，用以下命令确认对应的命名卷仍在。内置 MySQL 应有 `mysql_data` 和 `private_data`，外置实例只有后者。缺少预期卷时先停下，防止创建同名空卷。

```sh
docker volume ls --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME"
```

确认无误后启动**原版本**。已有实例跳过 `prepare`、`init` 和 `activate`。

```sh
docker compose up -d --no-build
python3 -B deploy/wait-ready.py --role serving
```

停机前先停止新请求，等待在途任务结束。临时停机用 `docker compose stop`。仅在需要移除容器且保留命名卷时用 `docker compose down`，不要附加 `-v`。

如需制作恢复副本，配套保存一致的数据库数据、`private_data`、私有目录、源码版本及匹配镜像。密钥材料单独加密保管。在隔离项目恢复并核对请求、知识内容和受保护资源，切勿直接在唯一副本上试验。

## 仅升级应用

[应用切换脚本](../../deploy/switch.py)只支持使用 Compose 自带 MySQL 的已有读写实例，要求表结构、MySQL 配置、数据库与网关镜像保持不变。升级会短暂中断应用。外置库、表结构变更、跨主机迁移及数据库版本升级需另行设计和演练。

1. **构建终端**使用同一检出中已审核的干净提交。保留原应用镜像和私有目录内的 `release.json`。只将原实例的 `HELM_NGINX_IMAGE` 和 `HELM_MYSQL_IMAGE` 固定摘要带入构建环境，避免重新拉取浮动标签。按第 1 节运行 `--sources`、`--build` 和 `--strict`，完成隔离回归。新清单位于 `deploy/release.json`，此时不要覆盖实例的清单。
2. **部署终端**加载仍在运行的旧实例配置。保持旧版本在线，暂停新请求，做只读预检。

```sh
. "$HOME/.local/share/helm-demo/env"
python3 -B deploy/switch.py
```

预检核对运行镜像、MySQL 配置、健康、静态资源和队列。存在在途请求、模型或工具调用、质量作业或待审批时先处理。若需核对额外的本机入口，两次命令均传 `--entry-port`。脚本会保留主端口 `HELM_PORT`，对每个不同端口分别检查就绪状态和全部静态资源，包括嵌入组件的原地址。

保护指定实验时，两次命令均传 `--experiment` 和 `--bps`，例如 100 表示 1%。各入口须返回同一个运行中的实验，比例、版本、阶段和分流配置须一致。切换后及失败恢复时仍逐端口对照预检快照。有任一项不符，按错误中的阶段和端口排查，未通过恢复检查时不要恢复流量。团队身份限制读取实验时，保留鉴权，暂停切换并通过授权流程复核。

3. **执行切换**前，独立核对已验收的完整 Git 提交号与预检结果，手动将已批准值设为 `APPROVED_COMMIT`。以下示例适用于没有额外入口和实验参数的实例。

```sh
python3 -B deploy/switch.py --apply "${APPROVED_COMMIT:?请先核对并设置已批准的完整提交号}"
```

脚本会再次预检，停后端，等旧写锁释放，复查队列，再启动新应用。成功后才更新私有 `release.json` 和 `env`。重新加载配置后按第 4 节验证。

```sh
. "$HELM_PRIVATE_DIR/env"
python3 -B deploy/wait-ready.py --role serving
docker compose ps -a
```

切换失败时脚本尝试恢复原应用镜像，不回退数据库。若恢复也失败，保持停写，核对原镜像 ID、数据库状态和写入锁，再使用原版本配置恢复。数据库已经接收新写入时，不得直接覆盖成旧库。

手动选用历史应用版本时，应使用对应的干净 Git 检出、已核验清单和镜像。不要只向当前检出复制历史清单，严格核对会阻止输入与清单不一致的版本切换。若存量网关只支持前端根目录脚本，而存量静态镜像只有子目录脚本，原组件入口已不可用，预检将先行阻断。请先恢复成套服务并确认两个入口，再尝试更新。

## 外置 MySQL

使用 [compose.external.yaml](../../compose.external.yaml)。它启动三个常驻服务和一次性 `migrate` 作业。外置库由部署方维护，不套用本机首装的 `prepare.py --from-release` 或应用切换脚本。

1. 先完成第 1 节应用构建。为外置实例准备独立项目名、端口、仓库外 0700 私有根目录和受保护的启动配置。固定 `HELM_FRONTEND_IMAGE`、`HELM_BACKEND_IMAGE` 和 `HELM_NGINX_IMAGE` 为已核对的引用，定义 `HELM_PRIVATE_DIR`、`HELM_PORT`、`COMPOSE_PROJECT_NAME` 和 `HELM_DB_ROLE=serving`。在该实例的启动配置中持久指定 `COMPOSE_FILE` 为外置文件的绝对路径。
2. 准备专用 MySQL 8.4 库及三个独立账号。`migrate` 负责建表和数据迁移，`serving` 有本库的查询和增删改权限，`verify` 只有查询权限。分别在同名目录中提供 `mysql.json` 和 `vault.key`，另备 `input/` 及第 2 节中的模型、来源和按需启用的团队配置。新库随机生成 32 字节密钥并用 64 位十六进制文本存储，三个角色使用同一份。已有实例使用原来的代次和密钥。
3. 按[连接校验](../../backend/src/main/java/local/modelui/persistence/MySqlSettings.java)在各角色文件设置相同的 `host`、`port`、`database`、`generation`，分别填入角色的 `user` 和 `password`。`generation` 是 8 至 64 个字母、数字、下划线或连字符。所有角色均设 `sslMode` 为 `VERIFY_IDENTITY`，使用证书匹配的主机名。自建 CA 需在各角色目录提供可读的 PKCS12 信任库，将 `trustStore` 指向容器内路径（例如 `/run/secrets/ca.p12`），在受保护的文件中配置 `trustStorePassword`。参考[外置库隔离测试](../../backend/tests/suites/mysql/mysql_external.py)。
4. 在 `helm/` 目录加载**外置实例**的启动配置后核对服务列表。

```sh
export COMPOSE_FILE="$PWD/compose.external.yaml"
docker compose config --quiet
docker compose config --services
```

只应列出 `frontend`、`nginx`、`backend`、`migrate`。确认网络可达和 TLS 身份校验后，新空库可从第 3 节的 `init` 作业开始，跳过加载内置实例配置和启动 `mysql` 的命令。已安装的实例按原角色启动，切勿重新初始化。

## 旧库交接

旧 SQLite 的接管会改变原服务的写入权限。先在隔离环境按[交接测试](../../backend/tests/suites/mysql/mysql_compose.py)演练。源目录应包含版本 8 的 `workflows.sqlite3` 和内容为 `helm-handoff-v1` 的 `service.lock`。旧服务必须实际支持停写协议，请勿手工伪造标记。目标 MySQL 应为已初始化的全新代次，保持 `mode=frozen` 和 `businessWrite=false`。

| 阶段 | 动作与判据 |
| --- | --- |
| 停止旧库写入 | 用[交接脚本](../../deploy/handoff.py)执行 `drain-source --legacy-dir` 并指定旧目录。确认源服务拒绝新请求，等在途任务处理完毕，停止旧进程。外置库的交接命令均需加 `--external` |
| 封存 | 对同一目录执行 `freeze-source`，确认旧进程已释放锁，生成私有目录的 `input/source.sqlite`。保持源端停写 |
| 导入、对账 | 通过第 3 节的 `docker compose run --rm -e MODEL_UI_DB_JOB=任务名 migrate` 依次执行 `import`、`reconcile`、`rollback-check`。每步确认成功。核对快照指纹、表行数、历史请求和外部回执。未决调用先向业务系统查证，避免重复派发 |
| 只读验证 | 使用 `HELM_DB_ROLE=verify docker compose up -d --no-build`，再执行 `python3 -B deploy/wait-ready.py --role verify`。核对历史工作流、会话与日志，确认业务写入被拒绝 |
| 交接写入权 | 经批准后停止核验后端，确认部署环境回到 `HELM_DB_ROLE=serving`，再执行第 3 节的 `activate` 作业和启动检查。保留旧库停写标记 |

[数据库作业](../../backend/src/main/java/local/modelui/persistence/MySqlJob.java)和[源端交接逻辑](../../backend/src/main/java/local/modelui/persistence/SourceHandoff.java)会验证目标身份、冻结状态和首次业务写入。确需退回旧库时，必须先停用新写入，核对源端与目标的未决回执，确认目标仍可冻结且从未接收业务写入，再按恢复方案使用 `restore-source`。它会停用目标代次。**首笔新业务写入后只允许在当前库前向恢复。**

## 故障排查

先加载目标实例的私有配置。只在可信终端检查日志，对外提供时去除凭据、业务内容和内部地址。

```sh
docker compose ps -a
docker compose port nginx 8080
docker compose logs --tail=50 migrate backend nginx
```

| 现象 | 优先检查 |
| --- | --- |
| 构建拒绝源码或 `--strict` 不符 | 核对 Git 工作树、当前提交、目标清单、镜像 ID 与基础镜像引用。不要手改摘要 |
| `migrate` 显示退出 | 退出码 0 为正常。非零时保留首个错误码，先核对角色、数据库是否就绪及版本 |
| `MYSQL_FROZEN`、`MYSQL_WRITER_BUSY` | 核对当前是只读核验还是正式写入，确认是否有其他服务或作业持有写锁。不要强制解锁或盲目激活 |
| `MYSQL_GENERATION_MISMATCH` 或密钥错误 | 保持停写，找回与当前数据库配套的代次、配置与密钥。改首装脚本或重生成密码不会更新已有卷中的账号 |
| `MYSQL_EXTERNAL_TLS_REQUIRED` 或证书校验失败 | 对照服务器证书、主机名、信任库容器路径和各角色配置，保持身份校验开启 |
| 网关返回 403 或 502 | 403 核对回环 Host、同源地址及团队授权。502 核对后端健康和迁移结果。先确认浏览器端口与实际映射一致 |
| 模型保存成功但调用失败 | 核对上文的配置来源、出站许可、代理可达性、模型名称和供应商授权。保存成功只证明配置已写入 |
