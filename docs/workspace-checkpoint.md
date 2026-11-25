# Checkpoint 与 Workspace

> 类型:设计规范。
> 性质:现行文档。
> 归因:执行环境模型。

## 概念

| 概念 | 含义 | 生命周期 |
| --- | --- | --- |
| **checkpoint** | 持久镜像语义的文件快照，是 checkpoint 树上的一个节点 | 持久；管理端可原地编辑、fork 或删除叶子 |
| **workspace** | 某个 root 进程运行期间独占的临时文件空间，由某个 checkpoint fork 而来 | 仅存在于进程运行期间；root 进程结束后自动封存为 checkpoint 并被销毁 |

不再存在“全局工作区”。文件只属于两类容器：

- checkpoint 快照（持久）；
- workspace（临时）。

checkpoint 仍保持为一棵树：每个 checkpoint 记录 `parent_seq`；从 checkpoint fork 出的 workspace 在结束时生成该 checkpoint 的子节点。

## 生命周期

1. 用户创建初始 checkpoint（空快照），直接在 checkpoint 上编辑文件。
2. 用户可以从已有 checkpoint fork 一个完全相同的子节点，再编辑子节点；也可以原地编辑 checkpoint。
3. 启动进程时选择 checkpoint 和该快照内的 workflow 文件。执行环境同步：
   - 复制 checkpoint 的全部文件生成一个 workspace；
   - 以该 workspace 启动 root 进程。
4. 同一 root 进程树内的所有子进程共享这个 workspace。
5. root 进程进入任意终止状态（completed / failed / terminated / killed / lost）时：
   - 以 workspace 当前文件生成一个新 checkpoint，父节点为 workspace 当前 head；
   - 销毁 workspace（文件和元数据都删除）。
6. 如果执行器崩溃，执行环境在启动或进程创建时对账：进程已终止或已不存在的 workspace 会被自动封存并销毁。

进程运行期间手动创建 checkpoint、恢复 checkpoint 只影响该 workspace 的 head 和文件，不影响其他 workspace。

## 树上的运行空间

检查点树同时显示持久 checkpoint 和临时 workspace，二者不是同一种节点：

- checkpoint 保持原有编辑、fork 语义；运行中的 workspace 用虚线边框和连线标记，并显示“受保护”。
- workspace 挂在它的当前 `head_seq` 下，详情保留最初的 `checkpoint_seq`、root 进程 ID、实际进程状态、文件清单，以及相对当前 head 的只读差异。进程手动保存或恢复 checkpoint 时，临时节点随 head 移动；恢复到 0 后作为独立临时节点显示。
- 管理端不能编辑、fork 或删除 workspace。所属进程仍按现有权限读写自己的 workspace；只读保护不影响进程运行、保存和恢复。
- 树每 5 秒刷新；切到后台时暂停。root 结束并完成封存后，workspace 节点消失，对应的最终 checkpoint 接替显示。
- 树接口的 `items` 仍只包含 checkpoint，临时节点通过单独的 `workspaces` 数组返回，避免混入编辑器和启动镜像列表。

## 存储

- `checkpoints`：`{_id: seq, seq, name, parent_seq, files[], created_at, updated_at, source_workspace_id, source_process_id, auto, file_revision}`
- `workspaces`：`{_id: workspace_id, checkpoint_seq, head_seq, process_id, workflow_name, status, created_at, next_file_revision}`
- `workspace_files`：`{_id: "workspace_id:file_id", workspace_id, file_id, name, content, permissions, pinned, revision, created_at, updated_at}`

`seq` 是全局单调序号，只用作 checkpoint 身份和排序；workspace 文件与 revision 按 workspace 独立。

## API

管理端（无进程身份）：

- `GET /api/checkpoints`、`GET /api/checkpoints/tree`
- `POST /api/checkpoints` `{name, parent_seq?}`：新建空 checkpoint 或 fork
- `GET /api/checkpoints/{seq}`、`PATCH /api/checkpoints/{seq}`、`DELETE /api/checkpoints/{seq}`（仅叶子）
- `GET /api/checkpoints/{seq}/diff`
- `GET|POST /api/checkpoints/{seq}/files`
- `GET|PUT|DELETE /api/checkpoints/{seq}/files/{file_id}`、`PATCH .../pin`
- `GET /api/workspaces`：当前运行中的临时 workspace
- `GET /api/workspaces/{workspace_id}/inspect`：只读元数据、文件清单及当前差异；携带进程身份头的调用返回 403，不能用于绕过文件 ACL
- `DELETE /api/workspaces/{workspace_id}`：运行空间受保护，返回 403；仅保留内部失败清理与正常封存销毁

进程身份（`X-AAgent-Process-ID`）：

- `GET|POST /api/workspaces/{workspace_id}/files`
- `GET|PUT|DELETE /api/workspaces/{workspace_id}/files/{file_id}`、`PATCH .../pin`
- `GET /api/workspaces/{workspace_id}/checkpoints`：该 workspace 的 head 祖先链
- `GET|POST /api/workspaces/{workspace_id}/checkpoints/...`：创建、diff、restore
- `POST /api/workspaces/{workspace_id}/finalize`：封存为 checkpoint 并销毁，由执行器在 root 进程结束时调用

进程创建：

- `GET /api/processes/workflow-options?checkpoint_seq=`
- `POST /api/processes` `{checkpoint_seq, workflow_file_id, terminal_id, inputs}`

`checkpoint_seq` 省略时，执行环境选择包含该文件、序号最大的 checkpoint；显式传值优先。

## Benchmark

`benchmark_webui` 的任务配置必须包含 `checkpoint_seq` 和该 checkpoint 内的 `workflow_file_id`。`benchmark_worker` 为每个 episode 发送同一个 `checkpoint_seq` 创建进程，因此每个 episode 都从任务源 checkpoint fork 独立 workspace，互不继承上一轮的文件修改；episode 记录同时保存 `process_id` 和 `workspace_id` 便于追溯。

## 语义保证

- workspace 文件请求必须携带所属 root 进程的身份；进程只能访问自己的 workspace。
- checkpoint 管理接口只对管理端开放；运行中进程只能通过 workspace 作用域访问自己分支上的 checkpoint。
- checkpoint 恢复/手动创建会推进 workspace 的 head，因此最终自动 checkpoint 的父节点是最后一个 head。
- checkpoint 原地编辑或 fork 不会影响已经 fork 出的 workspace，也不会影响其他 checkpoint。
- 自动保存总是生成新节点，不覆盖起始 checkpoint。
