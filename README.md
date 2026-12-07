# Dormitory Repair Management System

宿舍报修管理系统（`dormitory-repair-management-system`）是基于 Python、Flask 和 SQLite 的浏览器端应用。
当前版本提供 **M1 用户权限**模块。

## 当前版本

`v0.1.0` · M1 用户权限

已实现：

- 学生、工人、管理员三类角色账号登录与退出。
- SQLite 账号表和角色约束；密码使用 Werkzeug 哈希保存。
- 登录会话加载、停用账号拦截和未登录页面保护。
- 按角色显示工作台身份；M2～M4先以规划状态展示。
- 深绿色、白色、直角边框的响应式浏览器界面，支持键盘焦点和移动端布局。

本模块对应需求规格书中的 **FR-05 登录退出**、NFR-03 权限控制、NFR-04
凭据与会话管理，并为 M2～M4提供统一会话入口。

## 本地运行

需要 Python 3.11 或更高版本。建议使用虚拟环境：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python run.py
```

浏览器打开 <http://127.0.0.1:5000>。首次启动会在 `instance/dormitory.sqlite3`
创建演示账号：

| 角色 | 账号 | 密码 |
|---|---|---|
| 学生 | `student001` | `Student@123` |
| 工人 | `worker001` | `Worker@123` |
| 管理员 | `admin001` | `Admin@123` |

演示账号只用于本地演示，部署到其他环境时应通过环境变量设置
`SECRET_KEY`并更换账号密码。

## 验证

```powershell
python -m pytest
```

当前测试覆盖登录页、合法登录、错误密码拒绝、未登录访问拦截和退出会话清理。

## 技术文档

模块结构、会话处理与需求对应关系见 [M1 用户权限模块说明](docs/M1-user-permissions.md)。

## 后续模块边界

- **M2 基础资料**：宿舍、故障类别、维修工服务类别。
- **M3 工单流转**：维修申请、工人接取、提交完工记录、学生确认。
- **M4 工单查询**：按角色查看工单状态和过程历史。

以上模块尚未实现。
