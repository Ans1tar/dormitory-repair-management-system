# M2 基础资料模块

## 职责与结构

M2 负责宿舍、故障类别、工人服务类别和学生宿舍关联，对应 FR-07 管理员基础支持中的资料维护部分。
管理员可以管理资料，学生和工人只能通过其他模块读取有效资料，不具有维护权限。
账户创建和账户启停属于 M1，当前仅提供已有账号的关联维护。

| 文件 | 职责 |
|---|---|
| `app/reference.py` | 管理员页面、表单解析、结果展示 |
| `app/reference_service.py` | ReferenceService：权限、业务校验和事务边界 |
| `app/reference_repository.py` | SQL 读写及未完成工单的只读资格检查 |
| `app/db.py` | 数据表、旧数据库备份与增量升级 |
| `app/security.py` | 登录、退出与资料表单的 CSRF 校验 |
| `app/templates/reference/` | 宿舍、类别和关联管理页面 |
| `tests/test_reference.py` | 权限、约束、回滚、兼容升级等行为测试 |

## 服务接口

调用者身份来自服务端会话中的 `g.user`，不接受表单传入的操作者角色。
写入开始后再次读取操作者账号，验证其仍启用且为管理员。
写接口返回 `{code, message, data}`；业务失败使用带 `code` 和 HTTP 状态的 `ReferenceError`。

| 设计接口 | 实现 | 结果或约束 |
|---|---|---|
| `M2.saveRoom(C,input)` | `ReferenceService.save_room()` | 稳定宿舍 ID、启停状态；楼栋与房间号组合唯一 |
| `M2.saveCategory(C,input)` | `ReferenceService.save_category()` | 稳定类别 ID、启停状态；类别名称唯一 |
| `M2.setWorkerCategories(C,workerId,ids)` | `ReferenceService.set_worker_categories()` | 保存类别集合；拒绝非工人、停用工人、无效或新增停用类别 |
| `M2.getRoom/Categories(C,id)` | `get_room()`、`list_rooms()`、`list_categories()` | 向后续模块提供有效资料读取；停用列表仅管理员可读 |
| 学生宿舍关联 | `ReferenceService.assign_student_room()` | 启用学生关联有效宿舍；已有的停用宿舍关联可保留 |

## 浏览器入口

| 页面 | 地址 | 方法 |
|---|---|---|
| 宿舍列表 | `/reference/rooms` | GET |
| 新增/编辑宿舍 | `/reference/rooms/new`、`/reference/rooms/<id>/edit` | GET、POST |
| 类别列表 | `/reference/categories` | GET |
| 新增/编辑类别 | `/reference/categories/new`、`/reference/categories/<id>/edit` | GET、POST |
| 工人服务类别 | `/reference/workers`、`/reference/workers/<id>/edit` | 列表 GET；编辑 GET、POST |
| 学生宿舍 | `/reference/students`、`/reference/students/<id>/edit` | 列表 GET；编辑 GET、POST |

这些地址返回 HTML 页面。修改成功后使用 303 跳转回列表，避免刷新页面时重复提交。
失败时保留表单内容并显示原因；参数错误为 400，越权为 403，不存在为 404，冲突为 409。

## 数据约束

- `dorm_room`：楼栋编码 1～30 字符，房间号 1～20 字符，组合唯一，支持启停。
- `fault_category`：类别名称 1～50 字符，去除首尾空白后校验，名称唯一。
- `worker_category`：工人 ID 与类别 ID 为联合主键，均使用外键；不允许重复关联。
- `app_user.room_id`：关联宿舍外键。旧学生账号允许暂时为空，管理员关联后供后续报修使用；M2 不改变账号角色。
- 宿舍和类别不提供删除接口，编辑保持 ID；M3 工单保存申请时的历史快照，资料改名不应覆盖快照。

## 事务与未完成工单保护

各写操作使用 `BEGIN IMMEDIATE` 开始 SQLite 写事务，在同一事务中检查账号、资料、未完成工单并保存。
SQLite 对写入串行化，M3 在同一数据库的事务中复核资格，避免检查与写入之间的竞争。

移除工人服务类别前，Repository 只读 `repair_ticket` 中该工人处于 `IN_PROGRESS` 或 `PENDING_CONFIRM` 的类别。
这些类别必须仍包含在保存集合中，否则整个修改回滚。已完成工单不阻止调整服务范围。
停用类别后，已有的工人关联可保留，但不能新增该停用类别的关联；保存其他类别时不会强制移除它。

M2 不导入或调用 M3 服务，资格检查只依赖 Work Repository。当前集成测试通过真实 M3 流转创建维修中及待确认工单，验证移除类别会被拒绝，完成工单后可调整；另有竞争测试验证接取与范围调整不会同时成功。
从 M2-only 旧数据库启动时如果尚无工单表，Repository 按没有未完成工单处理。

## 独立运行与升级

M2 使用项目共用的 Flask 应用、M1 身份会话和 SQLite 连接；M3、M4 完工后仍保持模块独立。
在项目根目录运行 `python run.py` 后，以管理员账号进入“基础资料”；不直接运行 `reference.py`。

启动时创建缺失的表。检测到 v0.1 账号表缺少 `room_id` 时，先用 SQLite 在线备份接口保存升级前数据库，再追加字段。
重复启动不会重建账号或清空资料。数据库与备份均由 `.gitignore` 排除。
