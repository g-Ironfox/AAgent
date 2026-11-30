# AAgent

**Workflow RSI infra** · 用 Workflow 快速验证 RSI 设计

AAgent 是面向 Workflow 级递归自我改进（RSI，Recursive Self-Improvement）的实验基础设施。它以 Workflow 及其文件为改进对象：提示词、控制流、经验和策略都可以直接修改，不需要训练模型。候选生成、校验、评估、接受与回退都由 Workflow 表达，和任务流程共用同一套执行、版本化与权限机制。

AAgent 把 RSI 实验建立在明确的基础设施语义上：内核、调度、checkpoint 和 ACL ；候选改动的执行、版本、权限和回退都有可组合的原语，因此实验可以稳定地反复运行和比较。

> Workflow 是可 diff、可校验、可回滚的 Agent 程序。

![Workflow 编辑器](docs/images/workflow-editor-overview.png)

*画布即契约：节点、端口和连线都是显式声明；函数是真实的子图边界。*

项目还在快速演进，遇到设计与实现不一致时以源码为准；协议和权限语义以 `docs/` 下的现行文档为准。

## 设计原则

- **策略即 Workflow**：iterator、评估器、回退控制器都是 Workflow。换一种 RSI 设计，只需换 Workflow、文件布局和 ACL，内核保持不变。
- **执行与决策分离**：内核专注可靠执行；提议由 Workflow 决定，合法性由校验器决定，效果由任务结果检验。
- **状态所有权单一**：进程表、就绪队列和终端输入缓冲区只有 `agent_runtime` 写；页面与调度可视化只读公开投影。
- **权限写进文件**：读写等级和 checkpoint 能力是文件元数据，随文件走、随 checkpoint 走，不依赖调用方自觉。
- **失败可回退**：平台提供 checkpoint、restore 和文件版本恢复；回退到哪一层、恢复哪些组件，由实验设计决定。

## 快速验证 RSI 设计

RSI 实验通常需要回答几个问题：候选从哪来、怎么校验、谁来接受、如何评估、失败怎么回退。AAgent 为每个问题提供可组合的原语：

| 设计角色 | 平台原语 |
| --- | --- |
| 候选生成 | 任意 Workflow：LLM、规则、工具、子进程、终端 |
| 候选校验 | Workflow 校验与编译（进程创建时）；自定义校验 Workflow / 工具 |
| 接受与提交 | 文件 ACL、`workspace.update_file`、revision CAS |
| 评估 | 任务结果、节点轨迹、日志、checkpoint 差异（用于归因） |
| 回退 | `workspace.create_checkpoint` / `restore_checkpoint`、`workspace.get_file_recovery_plan` |

这些原语可以自由组合：合并评估与接受、跳过回退，或并行评估多个候选。

迭代器本身是一个普通 Workflow：读取轨迹、调用模型、生成候选，并通过固定或动态的文件节点写回。换一种 RSI 设计，只需要换一个 Workflow，例如：

- 换候选生成器：从“让 LLM 重写整个流程”换成“只改一个提示词或参数”；
- 换评估方式：从任务成功率换成人工审批、轨迹规则或另一个 Workflow；
- 换回退粒度：从整 workspace 恢复换成单文件版本恢复，或按组件选择；
- 换迭代节奏：每个 episode、每 N 个任务，或由外部事件触发。

这些变化主要落在 Workflow 和 ACL 上，调度器和内核保持不变。AAgent 让这些实验可以快速搭建，并让每次改动都有版本、权限和回退边界。

### 示例：ALFWorld 经验迭代 + 主流程演进

[`experiments/alfworld-recovery-scope/`](experiments/alfworld-recovery-scope/README.md) 是一个可替换的示例，演示如何把一种 RSI 设计落到平台上。它把 ALFWorld 的一个 episode 拆成：

- **bootstrap**：固定引导，驱动环境、记录轨迹、调用主流程，并在异常时逐版本恢复；
- **main**：可演进主流程，决定每一步动作；
- **iterator**：人为设计的迭代 Workflow，总结经验并提议新的 main；
- **stable-main**：安装时冻结的恢复底线；
- **experience / reference**：可写经验与只读节点参考。

iterator 是一个普通 Workflow，由固定执行图约束；平台调度器只负责执行它。换一套 RSI 设计，可以把它整体替换成另一个 Workflow。示例中 ACL 把 bootstrap、stable-main、参考文档和 iterator 自身挡在写门槛之外；固定执行图再把实际写目标限定为 main 和 experience，main 也不能反过来扩权。每次 episode 只产生一个 main 提议；`ready` / `unchanged` / `rejected` 都会记录，拒绝或不变的候选不写文件。这条回路同时是一个受控实验：比较整对回退（workflow + guidance）与按组件选择回退的残余危害和保留收益，结论以任务指标为准。

在这个示例里，iterator 生成候选，`workspace.prepare_main_update` 校验候选，固定文件节点与 ACL 完成提交，ALFWorld `success` / `score` 用于评估，`stable-main` 与 main 版本回退负责兜底。

当前 bootstrap 的自动恢复只替换 main 文件；整 workspace 恢复已经有对应的权限位和 API，“整对回退 vs 按组件回退”的策略控制器仍待补齐。

更小的起点是 [`docs/examples/restricted-agent/`](docs/examples/restricted-agent/README.md)：三个固定工作流加一份经验文件，只迭代经验，不改主流程；安装脚本会创建文件、绑定 ID 并建立初始 checkpoint。

#### 示例的变更边界

这些边界由示例回路的 `workspace.prepare_main_update` 实现；换一种 RSI 设计时，按同样方式定义自己的候选校验和能力白名单。

| 风险 | 机制 |
| --- | --- |
| 候选不是合法 Workflow | Workflow 2.0 Schema、语义校验与编译 |
| 借演进扩权 | 冻结根接口、模型绑定、工具声明和绑定读取链；禁止新增工具、终端 I/O、Session、子进程 |
| 覆盖并发修改 | revision CAS；过期 revision 直接拒绝 |
| 改到不该改的文件 | `runtime` / `required` 等级与 checkpoint 能力 |
| 坏版本上线 | `stable-main`、演进前 checkpoint、按文件恢复计划 |
| 演进不可审计 | 节点轨迹、checkpoint 差异、只读公开投影 |

候选首先必须通过 Workflow 校验与编译，然后才进入效果评估。静态校验覆盖结构与能力边界，实际效果由任务指标检验。

## 内核与调度

调度循环的核心只有一件事：把 ready 队列里的 `process_id` 交给执行器，并把执行结果原子地写回内核。

- **单写者内核**：进程表、ready / blocked 集合、终端输入缓冲区和 Context 都在内核 Redis 库；只有 `agent_runtime` 写。页面和调度页读的是公开投影。
- **执行围栏**：`claim` 时为本次执行分配 `execution_id`；提交时校验状态与围栏，过期执行的结果不会覆盖新状态，也不会重复入队。
- **时间片**：单次最多连续执行 500 ms，或直到节点挂起、结束；之后重新排队。节点之间不会长期独占调度器，但单个长节点（例如一次 LLM 调用）仍会占用执行器。
- **原子提交**：进程记录、就绪 / 阻塞集合、终端路由和公开投影在同一个 Redis 事务里提交。
- **空闲等待**：ready 为空时阻塞在公开事件队列，不忙轮询；终端输入、进程命令等事件到达后唤醒匹配的进程。
- **子进程**：父进程挂起与子进程创建在同一个事务；子进程共享 workspace，退出后唤醒父进程并带回 `result-json` / `error-json`。
- **崩溃恢复**：启动时从内核重建公开投影；MongoDB 中未结束但内核已不存在的记录标记为 `lost`；失去 root 的 workspace 自动封存。

| 状态 | 含义 |
| --- | --- |
| `ready` | 已进入就绪队列，等待被领取 |
| `running` | 已被领取，持有本次 `execution_id` |
| `blocked` | 等待 `wait_for` 指定的终端消息或子进程退出 |
| `completed` | 正常执行到 Output |
| `failed` | 执行异常 |
| `terminated` | 被主动终止 |
| `killed` | 强制终止整棵进程树 |
| `lost` | 启动对账时发现内核状态已不存在 |

终端进程是唯一不参与调度的进程类型：它只维护输入缓冲区，状态为 `waiting_for_input`。`read_terminal_queue` 原子取走当前批次；队列为空时挂起，消息到达时原子唤醒并重试。提前输入会留在缓冲区里，不会被丢弃。每个 root 进程拥有对外的 `terminal_id`；子进程在树内交接终端路由，外部看到的仍是一条连续消息流。

公开投影是单向的：`agent_runtime` 发布，页面读取，运行时从不读取它做调度决策。前缀由 `PUBLIC_SCHEDULER_PREFIX` 配置（默认 `aagent:scheduler`），包含 `:processes` 状态 Hash、`:ready` 就绪 List、`:running` / `:blocked` / `:waiting_for_input` Set 和 `:meta` 同步时间。投影与内核写入复用同一个 Redis 实例的跨库事务，因此成功提交不会出现投影滞后；这层隔离是数据所有权边界，网络隔离需要额外的部署措施。

单写者避免同一进程被多个 runtime 同时推进；投影与内核分离，页面或调度可视化服务故障、重启不会反向影响调度。

RSI 需要可比较的执行：同一进程不会被并发领取两次；挂起必须对应明确的等待对象；一次执行片段的进程状态与调度索引要么全部提交、要么全部不生效；页面或可视化服务重启不影响调度。于是“某个版本表现如何”才是可比较的。

## 进程模型

AAgent 的进程模型借用了操作系统的几个概念：

| 操作系统 | AAgent |
| --- | --- |
| 进程 | workflow 进程；terminal 进程只维护输入缓冲区，不参与调度 |
| 地址空间 | workspace：root 进程运行期间的临时文件空间 |
| 进程组 / 会话 | 以 root 为根的进程树；`root_process_id` 在整棵树内不变 |
| 控制终端 | 对外的 `terminal_id`；子进程在树内交接路由 |
| fork + exec | `spawn_and_wait_subprocess`：从 workspace 读取子 Workflow 并启动子进程 |
| 快照 | checkpoint：root 结束时 workspace 自动封存 |

### 每个 workspace 只有一个 root

root 进程从某个 checkpoint 和其中的 Workflow 文件创建。对 root 来说，`root_process_id == process_id`，它持有该 workspace 的 `workspace_id` 和身份令牌。workspace 的生命周期只跟 root 走：root 进入终态后，执行环境把 workspace 封存为当前 head 的子 checkpoint，然后销毁 workspace。

子进程由 `spawn_and_wait_subprocess` 创建：

- `parent_process_id` 指向创建它的进程；
- `root_process_id` 继承父进程，整棵树内保持不变；
- `workspace_id` 与父进程相同，共享同一个 workspace；
- 子进程不会创建新的 workspace，也不会成为新的 root；
- 子进程从 workspace 中的 Workflow 文件取得自己的 `runtime` / `checkpoints` 权限，并取得独立的随机身份令牌。

因此，子进程结束不会封存 workspace；只有 root 结束才会。

### 等待与唤醒

父进程执行到 `spawn_and_wait_subprocess` 时，会读取当前 workspace 中的子 Workflow 文件、校验输入，然后在同一个事务里挂起自己并创建子进程：

```text
parent: blocked, wait_for = { kind: process_exit, process_id: child }
child:  ready,   parent_process_id = parent, root_process_id = root
```

子进程进入 ready 队列，父进程让出执行器。子进程结束后，内核在同一个事务里写入子进程终态并唤醒父进程；父进程从 `result-json` 或 `error-json` 继续。父进程阻塞期间不占执行时间片，也不轮询子进程。

### 进程树的终止

`terminate_process_tree` 终止目标及其后代，并唤醒树外等待者；`kill_process_tree` 从任意节点定位 root，强制终止整棵树并关闭 root 终端会话。root 终止会触发 workspace 封存；`terminate_process_tree` 只终止子进程时，父进程被唤醒，workspace 保持运行。

## Workflow 2.0

Workflow 是 Agent 的控制流语言。节点之间的连接同时表达执行顺序和数据依赖，因此复杂行为仍然可以被追踪、替换和复用。

- **强类型端口**：内建 `content`、`number`、`map-content`、`list-content`，以及 Workflow 局部 `struct:<id>`。数据连线的类型必须与两端端口精确一致；类型不匹配的连接在编辑器里就画不出来，运行时还会再校验一次。
- **当前实现 40 种节点**：覆盖接口、分支、循环、局部函数、Context、Session、LLM、本地工具、远程工具、终端和子进程。
- **局部函数**：函数是真实的子图边界：数据连线只允许在同一函数内部，或从祖先到子空间；跨边界共享状态必须显式使用 Context。
- **Context 与 Session**：Context 按调用树隔离，子进程可读写祖先 Context，默认 TTL 86400 秒；Session 存入 MongoDB，不随调用结束清理。
- **分支与错误通路**：Router、Foreach、While Pop 提供控制分支；子流程和 JSON 工具带 `error-out` / `error-json`，失败可以进入显式恢复路径。
- **先校验再执行**：管理端与 Agent 都做 Schema 和语义校验，包括 Struct 引用、动态端口、连线类型和函数边界；编辑器里的草稿不等于可执行 Workflow。

| 类别 | 节点 |
| --- | --- |
| 接口与图 | `input`、`output`、`function_input`、`function_output`、`function_call`、`router`、`foreach`、`while_pop` |
| 数据构造与转换 | `construct_message`、`construct_content`、`construct_map_content`、`construct_struct`、`map_content_get`、`number_to_content`、`deserialize_json`、`struct_get`、`struct_update`、`struct_to_json`、`json_to_struct`、`construct_list`、`list_append`、`list_length`、`list_get`、`list_slice` |
| 模型、本地与远程工具 | `llm`、`tool`、`local_tool`、`json_tool`、`remote_sync_tool`、`remote_async_tool`、`construct_tool` |
| 状态 | `context_create`、`context_read`、`context_write`、`session_create`、`session_read`、`session_write` |
| 终端 | `read_terminal_queue`、`output_to_terminal` |
| 组合 | `spawn_and_wait_subprocess` |

`local_tool` 是兼容节点；`tool` 节点按 `metadata.tools` 的 `kind` 选择 local 或 remote。

| 工具类型 | 执行位置 | 发现方式 |
| --- | --- | --- |
| 本地工具 | `agent_runtime` 进程内的 `tools/` | runtime 把 schema 写入公共 Redis，编辑器读取 |
| 远程工具 | `tool_provider`，经 `tool_server` 调度 | `tool_server` 的 Provider 注册表 |

编辑器（`workflow_editor`，8082）只负责设计、导入和导出 JSON，不直接写 checkpoint；文件进入 checkpoint 后，由 WebUI 的检查点编辑页保存内容并设置权限。完整字段、类型和语义见 [Workflow 2.0 协议规范](docs/protocol/workflow_2_0.md)。

## Checkpoint 与 Workspace

checkpoint 是持久镜像，workspace 是 root 进程运行期间独占的临时文件空间。

- **checkpoint 树**：每个 checkpoint 记录 `parent_seq`，可以从任意节点 fork 子节点，也可以原地编辑。
- **workspace 生命周期**：启动 root 进程时，从选定 checkpoint 复制全部文件生成 workspace；同一进程树内的子进程共享它。root 进入任意终态后，workspace 自动封存为当前 head 的子 checkpoint，然后被销毁。
- **运行中的 workspace 受保护**：检查点树把它显示为虚线节点，可查看元数据、文件清单和相对 head 的只读差异，但不能编辑、fork 或删除；所属进程仍按 ACL 读写。
- **恢复语义**：`restore_checkpoint` 把整个 workspace 恢复到分支祖先，包括文件内容和权限；会移除快照之后新增的文件，但保留已持久化的 checkpoint 历史，不恢复运行中的进程状态。`seq=0` 表示空 workspace。
- **自动封存不覆盖历史**：root 结束时总是生成新节点，起始 checkpoint 保持不变。

进程内的 workspace 工具直接使用这套语义：

| 工具 | 用途 |
| --- | --- |
| `workspace.list_files` / `get_file` / `create_file` / `update_file` / `delete_file` | 按进程 ACL 读写当前 workspace |
| `workspace.list_checkpoints` / `checkpoint_tree` / `get_parent_checkpoint` / `checkpoint_diff` | 查看分支、父节点和差异 |
| `workspace.create_checkpoint` / `restore_checkpoint` | 手动快照与整 workspace 恢复 |
| `workspace.get_file_recovery_plan` | 沿当前分支读取某文件的旧版本，以 stable 文件为底线，只读 |
| `workspace.prepare_main_update` | 示例回路用的 ALFWorld main 变更门：revision CAS、Workflow 校验与编译、能力边界检查；不执行、不写入 |

完整生命周期、API 和存储结构见 [Checkpoint 与 Workspace](docs/workspace-checkpoint.md)。

## 文件 ACL

文件 ACL（访问控制列表）是文件元数据的一部分。每个文件保存两组读写等级和三个独立的 checkpoint 能力：

```json
{
  "permissions": {
    "runtime": { "read": 3, "write": 2 },
    "required": { "read": 1, "write": 3 },
    "checkpoints": { "read": true, "create": false, "restore": false }
  }
}
```

| 字段 | 决定什么 | 典型用途 |
| --- | --- | --- |
| `runtime.read` / `runtime.write` | 执行这个文件时，进程取得的读写等级 | main 以低权限运行，只能读经验 |
| `required.read` / `required.write` | 其他进程访问这个文件时，需要达到的门槛 | stable-main 要求写 4，iterator 改不动 |
| `checkpoints.read` / `create` / `restore` | 进程能否查看、创建、回滚 workspace checkpoint | bootstrap 可恢复，main 不行 |

上表的典型值取自 ALFWorld 实验回路。等级是非负整数，数值越大权限越高；读、写分别比较，进程等级不低于文件门槛才允许操作。两组等级独立设置，不会彼此限制。

- **继承**：root 进程从启动的 Workflow 文件取得 `runtime` 和 `checkpoints`；子进程直接采用目标文件的 `runtime`，不以父进程等级为上限；新建文件的两组读写权限都继承创建进程的运行权限，修改已有文件保留原权限。
- **快照**：进程持有启动时的权限快照。之后修改文件权限，不会追溯改变已启动进程。
- **默认值**：已有文件和缺少权限的旧进程读写等级均为 0；管理员新建文件的默认等级也是 0。
- **校验**：workspace 工具和子 Workflow 加载会自动携带 `X-AAgent-Process-ID: <process_id>:<token>` 与 `workspace_id`。`agent_environment` 从内核进程表读取实际等级，校验随机令牌与 workspace 归属，并对每次文件操作检查权限；列表只返回可读文件，权限不足返回 403。
- **checkpoint 能力**：三个开关互不隐含，缺省均为 `false`；文件读写等级再高也不会自动获得这些能力。

文件 ACL 表达“谁能读写哪个文件”，固定工具节点和 revision CAS 表达“只能改这个 ID、这个版本”。两者叠加，才能把演进限制在 main 和 experience 上。

文件 ACL 是应用层权限；对不受信任代码的强隔离需要额外的操作系统级沙箱。未携带进程身份的管理 API 具有管理权限，管理 API、Redis 和 MongoDB 必须放在可信访问范围内。完整规则与信任边界见 [进程、Checkpoint 与 Workspace 权限](docs/process-permissions.md)。

## 可观测性与日志

AAgent 的执行观测分成三层：

| 层 | 内容 | 读取方 |
| --- | --- | --- |
| 内核状态 | 进程表、ready / blocked、终端输入缓冲区、Context | `agent_runtime`；`agent_environment` 只读校验 |
| 公开投影 | 精简进程状态、调度索引、终端会话 | `agent_environment`、调度页 |
| 持久进程日志 | 进程记录、节点轨迹、生命周期事件、输入输出 | `/logs` |
| 终端消息 | 按 `terminal_id` 隔离的输入输出历史 | 终端页 |

### 进程日志

`/logs` 以进程为单位展示执行记录，数据来自 MongoDB 的 `process_logs` 集合。每个 workflow 进程和 terminal 进程各有一条记录；页面通过 `GET /api/process-logs?limit=200` 读取，单次最多 500 条。

![进程日志](docs/images/process-logs.png)

一条记录包含进程身份、父子与 root 关系、状态、开始/结束时间、活跃与总耗时、当前等待和错误；workflow 记录还包含输入输出，以及两类轨迹：

- `events`：生命周期事件，包括创建、开始执行、再次调度、返回就绪、挂起、唤醒和终态；
- `nodes`：逐节点执行轨迹，记录节点 ID、名称、类型、状态、开始/结束时间和耗时；函数节点还带函数名与调用 ID。

页面把两者合并成“执行时间线”，默认隐藏常规的 `resumed` / `yielded`，保留创建、开始、挂起、唤醒、终态和节点轨迹。等待中的进程会显示等待原因和来源，例如“等待终端消息 · <process_id>”或“等待子进程退出 · <process_id>”。未结束时显示活跃耗时，结束后显示总耗时。

筛选支持状态、进程类型和关键词（进程 ID、工作流名、事件、等待原因）；自动刷新可选 2 / 5 / 10 秒或关闭。展开记录可查看进程信息、当前等待、执行时间线、输入输出和错误；运行中的 workflow 进程可以直接强制结束整棵进程树。标记为 `lost` 的记录会注明结束时间是启动对账发现丢失的时间，而不是真实完成时间。

### 调度可视化

按进程查看就绪、执行、挂起和等待输入的时间线，结束状态用菱形标记；点击进程可查看调度事件、等待对象和错误。右侧当前进程表独立于历史时间范围，可切换全部活跃、就绪队列、运行表、阻塞表和等待输入表，并显示父进程、等待对象、累计执行时间和快照时间。

![调度可视化](docs/images/scheduler.png)

调度页通过只读 `GET /api/scheduler` 读取公开 Redis 与 MongoDB，不访问内核库。甘特图支持最近 5 分钟到 24 小时以及不超过 7 天的自定义范围；历史最多加载 500 条，当前表最多显示 1000 条。默认每 2 秒刷新，可暂停、继续或立即刷新。

### 观测边界

日志是观测数据，不是调度依据。`agent_runtime` 以 Redis 内核状态为准；写入 `process_logs` 失败只记录异常，不会回滚或改变进程状态。

- 公开投影只发布进程 ID、类型、父子关系、终端关联、状态、等待对象和计时字段；不发布 Workflow 执行图、Context、输入输出或事件正文，调度页因此不需要访问内核库。
- `active_duration_ms` 是累计执行时间，不含挂起；`total_duration_ms` 是开始到结束的墙钟时间，只在终态写入。
- 进程日志按进程 upsert，`observed_at` 表示最近一次同步时间；它是观测快照，不是事务日志，精确的文件版本差异应看 checkpoint diff。
- 终端消息是另一条数据流：按 `terminal_id` 隔离保存在 MongoDB，终端页读取消息；内核只消费终端输入缓冲区。

## 检查点树

持久 checkpoint 与运行中的 workspace 在同一棵树里；虚线节点表示受保护的运行空间，右侧可查看文件差异和进程状态。

![检查点树](docs/images/checkpoint-tree.png)

## 架构

下图按实际依赖画出服务与状态面的主要读写方向；完整依赖见后面的矩阵。

```mermaid
flowchart LR
    subgraph 页面
        UI["webui :8081<br/>终端 / 检查点 / 调度 / 日志"]
        Editor["workflow_editor :8082<br/>画布编辑与导出"]
        Manager["manager_webui :8084<br/>模型 / 会话 / 文档"]
    end
    subgraph 服务
        Env["agent_environment :8080<br/>checkpoint / workspace / terminal API"]
        Runtime["agent_runtime<br/>调度器 / 执行器 / 本地工具"]
        ToolServer["tool_server :8083<br/>远程工具注册 / 调用 / 任务"]
        Provider["tool_provider<br/>工具 Provider"]
    end
    subgraph 状态
        Kernel[("Redis 内核库<br/>进程 / 队列 / 输入缓冲区 / Context")]
        Public[("Redis 公共库<br/>事件 / 会话 / 工具目录 / 投影")]
        Mongo[("MongoDB<br/>历史 / 文件 / 模型")]
    end
    LLM["模型 API<br/>DeepSeek / Kimi / ..."]

    UI -->|/api 同源代理| Env
    Manager -->|模型 / 会话 / 文档| Mongo
    Editor -->|模型目录| Mongo
    Editor -->|本地工具目录（运行时注册）| Public
    Editor -->|远程工具目录| ToolServer

    Env -->|checkpoint / workspace / 终端 / 日志| Mongo
    Env -->|create / kill / terminal 事件| Public
    Public -->|调度投影 / 终端会话| Env
    Env -.只读进程表.-> Kernel

    Public -->|create / terminal / kill 事件| Runtime
    Runtime -->|调度投影 / 终端会话 / 本地工具 schema| Public
    Runtime -->|claim / commit| Kernel
    Kernel -->|状态 / ready 队列| Runtime
    Runtime -->|workspace API| Env
    Runtime -->|进程日志 / 终端消息 / 模型与 Session| Mongo
    Runtime -->|远程工具：同步 / 异步| ToolServer
    Runtime -->|LLM 请求| LLM

    Provider -->|注册 / 心跳| ToolServer
    ToolServer -->|任务 / 调用| Provider
    ToolServer -->|任务状态 / Provider 投影| Public
    ToolServer -->|任务日志| Mongo
    Provider -.文档工具.-> Mongo
```

`Redis 内核库` 与 `Redis 公共库` 是同一个 Redis 实例的不同 DB。`agent_runtime` 既向公共库发布调度投影与终端会话，也从公共库读取外部事件；`agent_environment` 通过公共库投递命令并读取调度投影 / 终端会话，同时只读内核进程表校验 workspace 身份。

本地工具由 `agent_runtime` 进程内的 `tools/` 直接执行：`local_tool` 节点和 `tool` 节点中 `kind=local` 的声明走这条路径；remote 工具才经过 `tool_server`。本地工具的 schema 由 runtime 注册到公共 Redis，编辑器读取它来展示工具目录。

| 服务 | 主要依赖 | 用途 |
| --- | --- | --- |
| `webui` | `agent_environment` | 页面与 `/api/*` 代理；不直连 Redis / MongoDB |
| `workflow_editor` | MongoDB、Redis 公共库、`tool_server` | 模型目录、本地工具目录、远程工具目录 |
| `manager_webui` | MongoDB（Redis 仅健康检查） | 模型、Sessions、文档 |
| `agent_environment` | MongoDB、Redis 公共库、Redis 内核库（只读） | checkpoint / workspace / 终端、命令事件、调度读模型 |
| `agent_runtime` | Redis 内核库、Redis 公共库、MongoDB、`agent_environment`、`tool_server`、模型 API | 调度、执行、本地工具、workspace API、远程工具与 LLM 调用 |
| `tool_server` | Redis 公共库、MongoDB、Provider | 任务状态、回调队列、Provider 注册、任务日志 |
| `tool_provider` | `tool_server`、MongoDB、外部 API | 注册、执行工具、文档工具写入 |

- `webui` 不直接连接 Redis 或 MongoDB；它把 `/api/*` 同源代理到 `agent_environment`。
- `agent_environment` 负责 checkpoint / workspace 文件、进程创建、终端 HTTP IO 和调度读模型；只读内核进程表来校验工作流的 workspace 身份。
- `agent_runtime` 是唯一的内核写入者，负责执行、调度、终端输入缓冲区、Context 和公开投影；它也读取公共事件队列，并通过 workspace API 调用执行环境。
- `agent_runtime` 在进程内执行本地工具；`tool_server` 只负责远程工具的注册、调用和任务状态，`tool_provider` 通过 WebSocket 注册并实际执行远程工具。
- `manager_webui` 管理模型注册表、Sessions 和文档；`workflow_editor` 从 MongoDB 读模型、从公共 Redis 读本地工具目录、从 Tool Server 读远程工具目录。

`benchmark_worker` 与 `benchmark_webui` 属于 `benchmark` profile，未画入核心拓扑；它们通过 `agent_environment` 创建进程，并使用 Redis 队列与 MongoDB 保存任务和轨迹。

| 服务 | 端口 | 说明 |
| --- | --- | --- |
| `webui` | 8081 | 页面服务与 `/api/*` 反向代理 |
| `agent_environment` | 8080（容器内） | checkpoint 树、workspace、终端、进程命令与调度读模型 |
| `workflow_editor` | 8082 | Workflow 2.0 可视化编辑器，只导出 JSON |
| `tool_server` | 8083 | 远程工具注册、调用、任务状态与控制台 |
| `manager_webui` | 8084 | 管理 WebUI：Sessions、文档、模型 |
| `benchmark_webui` | 8085 | ALFWorld 评测控制台（`benchmark` profile） |
| `agent_runtime` | — | 调度器、Workflow 执行器与本地工具 |
| `tool_provider` | — | 远程工具 Provider，通过 WebSocket 注册到 Tool Server |

Redis 使用两个独立数字库，编号必须不同：

| 配置 | 默认库 | 数据 |
| --- | --- | --- |
| `REDIS_DB` | 0 | 公共事件队列、终端会话、工具注册及工具服务数据 |
| `REDIS_KERNEL_DB` | 1 | runtime 进程表、ready / blocked、内部终端索引、Workflow Context |

当前部署按单个 runtime 调度循环运行；`agent_environment` 必须保持单实例、单 worker，因为 `CheckpointStore` 依赖进程内锁和状态。变更库编号后不会自动迁移旧库中的运行状态。

## 快速开始

需要 Docker Desktop 与 Docker Compose。

```powershell
Copy-Item .env.example .env
# 填写模型密钥、MONGO_USER / MONGO_PASS 等配置
docker compose up --build -d
docker compose logs -f agent_runtime agent_environment webui
```

完整配置项见 [`.env.example`](.env.example)。

启动后：

- Agent WebUI：`http://localhost:8081`
- Workflow 编辑器：`http://localhost:8082`
- Tool Server 控制台：`http://localhost:8083`
- 管理 WebUI：`http://localhost:8084`

### 从画布到第一个进程

1. 在管理 WebUI 配置一个可用模型，记下模型 ID；Workflow 的 `llm.model` 使用它。
2. 在 Workflow 编辑器里搭好流程，导出 `.flow` JSON。
3. 打开 `http://localhost:8081/workspace`，新建 checkpoint，在 checkpoint 中创建文件并写入导出的 JSON。
4. 在检查点编辑页设置文件权限。需要用到 workspace 工具时，给 `runtime.read` / `runtime.write` 设置足够等级；新文件默认读写等级都是 0，只能访问门槛同为 0 的文件。要读取设置了 `required` 门槛的经验或参考文档，必须把 `runtime` 提到对应等级之上。
5. 打开终端页，选择 checkpoint 和其中的 Workflow 文件创建进程；输入通过终端进入内核，输出和进度可在 `/logs` 与 `/scheduler` 查看。

创建进程时请求会携带 `checkpoint_seq`、`workflow_file_id` 和输入值；执行环境先从 checkpoint fork 一个临时 workspace，再由调度器从就绪队列执行。进程结束后 workspace 自动封存回 checkpoint 树。

### 开发模式

`docker-compose.dev.yml` 挂载宿主机源码；改完代码不用重建镜像，手动跑入口即可：

```powershell
docker compose -f docker-compose.yml -f docker-compose.dev.yml up -d --build
```

发布时只用基础 compose 文件。生产配置中代码和静态资源都在镜像内，修改后重新构建对应服务：

```powershell
docker compose up -d --build agent_runtime agent_environment webui
```

### 隔离验收

不连接日常使用的 Redis / MongoDB：

```powershell
docker compose -p aagent-environment-test -f tests/environment/docker-compose.yml up -d --build --wait
docker compose -p aagent-environment-test -f tests/environment/docker-compose.yml run --rm verify
docker compose -p aagent-environment-test -f tests/environment/docker-compose.yml down -v
```

## 目录结构

```
agent_runtime/      调度器、执行器、Workflow 校验与编译、内置本地工具
agent_environment/  checkpoint / workspace 文件、进程创建、终端 IO、调度读模型
webui/              终端 / 检查点 / 调度 / 日志页面与 /api 代理
workflow_editor/    Workflow 2.0 画布编辑器
manager_webui/      模型注册表、Sessions、文档
tool_server/        远程工具注册、调用、任务状态与控制台
tool_provider/      远程工具 Provider（QQ / Bilibili / 文档 / 系统）
benchmark_webui/    ALFWorld 评测控制台
benchmark_worker/   评测 worker
benchmark_common/   评测任务配置与存储
alfworld_runner/    ALFWorld 环境适配
experiments/        RSI 示例与恢复范围实验
scripts/            Workflow 构建与安装脚本
docs/               协议、权限、checkpoint 文档与截图
tests/              隔离验收与 benchmark 测试
```

## 文档

| 文档 | 内容 |
| --- | --- |
| [Workflow 2.0 协议](docs/protocol/workflow_2_0.md) | 根对象、节点、端口、连线、Context、Struct、校验与执行语义 |
| [Checkpoint 与 Workspace](docs/workspace-checkpoint.md) | 概念、生命周期、树、API 与存储结构 |
| [进程、Checkpoint 与 Workspace 权限](docs/process-permissions.md) | 读写等级、checkpoint 能力、继承与信任边界 |
| [终端 HTTP IO](docs/terminal-io.md) | 写入输入、增量读取输出与 ALFWorld 适配约定 |
| [固定工作流与经验迭代](docs/examples/restricted-agent/README.md) | 三个固定工作流、经验文件与稳定备份的受限起点 |
| [ALFWorld 评测工作流](docs/examples/alfworld-agent/README.md) | bootstrap / main / iterator 的分工与 stable 备份 |
| [ALFWorld 恢复范围实验](experiments/alfworld-recovery-scope/README.md) | 恢复范围实验、演进迭代器、权限清单与复现命令 |
| [Tool Server](tool_server/README.md) | 工具协议、Provider 注册、接口与调用示例 |
| [Benchmark 控制台](benchmark_webui/README.md) | 任务发布、Redis 分发、轨迹与结果可视化 |

更多示例见 [`docs/examples/`](docs/examples/)，包括 [ReAct](docs/examples/react-human-in-loop.md)、[Tool Loop](docs/examples/tool-loop-agent.md) 和 [子流程 JSON](docs/examples/workflow-subprocess-json.md)。

## 状态与边界

- 项目处于实验阶段，架构和协议仍在调整；接口以源码和现行文档为准。
- 当前按单个 runtime 调度循环运行。
- 从旧版全局工作区升级时，旧工作区数据不会自动迁移为 checkpoint 树；先导出 Workflow 文件，再在新的 checkpoint 中导入。
- 文件 ACL 是应用层权限；对不受信任代码的强隔离需要操作系统级沙箱。管理 API、Redis、MongoDB 必须位于可信网络。
- 示例回路的 `workspace.prepare_main_update` 覆盖版本、语法与能力门禁；候选的实际效果由任务指标检验。
- Workflow 2.0 是当前执行格式；编辑器可自动迁移 1.6 / 1.7，其他旧版本不自动迁移。
- 仓库提供可复现的执行、版本化、权限与恢复基础设施，并附带一个可替换的 ALFWorld 示例回路；通用 RSI 方案由使用者在 Workflow 层设计。

## License

[Apache License 2.0](LICENSE)
