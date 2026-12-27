# GitHub 项目管理约定

仓库当前用 Issues、Pull Requests、标签和 Milestone 记录工作。Projects V2 看板暂未创建，因为当前 GitHub CLI 登录的项目权限尚未刷新。待 `huajuanoo741016` 的 `read:project` 与 `project` 权限生效后，按下列字段建立一个仓库看板。

## 当前 Milestone

`M4-M6 真实链路与项目整理`，截止 2027-01-31。

它统一收纳真实雷电历史链路、地图服务和线路身份的接入前置条件、前端联调与 GitHub 整理工作。脱敏教学数据只作为本地验证来源。

## 标签体系

### 模块

- `module:data` 数据接入、ETL 与口径
- `module:m4` 线路风险与态势大屏
- `module:m5` 历史回放与实时链路
- `module:m6` 雷电智能体

### 来源与阻塞

- `source:real` 需要真实或授权数据源
- `source:mock` 只使用模拟或合成数据
- `blocked:external` 等待外部服务、授权或数据

### 流程与优先级

- `status:ready` 可以开始实现
- `status:review` 等待审阅或验收
- `priority:high` 当前阶段优先事项

## 建议的 Projects V2 字段

创建看板后添加以下字段，并把 Issue 和 PR 统一加入。

| 字段 | 类型 | 取值 |
|---|---|---|
| Status | Single select | Backlog、Ready、In progress、Blocked、In review、Done |
| Module | Single select | Data、M4、M5、M6、Docs |
| Source | Single select | Mock、Local history、Authorized production |
| Priority | Single select | P0、P1、P2 |
| Milestone | Milestone | 使用仓库 Milestone |
| Owner | Assignees | GitHub 负责人 |

## 推荐视图

1. **交付流** 按 Status 排序，显示全部开放 Issue 和 PR。
2. **真实链路** 过滤 `source:real` 或 `blocked:external`，只看外部依赖和验证入口。
3. **前端联调** 过滤 `module:m4` 或 `module:m5`，按 PR 和验收状态排序。
4. **智能体** 过滤 `module:m6`，按工具、报告、回放和能力边界分组。

## 当前已整理

- 建立了新的模块、来源、阻塞、状态和优先级标签。
- 为开放 Issue #1、#3、#7、#11、#12、#20、#21、#22、#34 设置了标签和 Milestone。
- 为开放 PR #16、#30、#35 设置了对应标签和 Milestone。
- 新建 Issue #34 跟踪真实雷电观测、生产地图和授权线路适配。

## 合并前检查

- PR 关联 Issue，说明数据来源、测试命令和未完成项。
- 公开仓库不提交真实雷电 CSV、线路台账、密钥、衍生帧或模型权重。
- 生产数据接入必须写明供应商、坐标系、数据版本、时间延迟、去重和断流策略。
- 真实源未配置时，接口返回 `not_configured`，前端显示待接入。
