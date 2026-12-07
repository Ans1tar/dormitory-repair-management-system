# 本地数据库维护

## 数据范围

`instance/dormitory.sqlite3`保存账号、宿舍、故障类别、工人服务范围、工单、完工/确认记录和事件。
`auth_session`保存随机会话标识的摘要，`audit_log`仅保存操作者、操作对象、结果及时间，不保存密码、电话或表单正文。
运行数据库、签名密钥、备份、维护锁和性能报告都由 `.gitignore`排除在 Git 之外。

## 在线备份及检查

在项目根目录运行：

```powershell
.\.venv\Scripts\python.exe manage.py backup
.\.venv\Scripts\python.exe manage.py check
```

备份通过 SQLite 在线备份接口读取一致性快照，不会覆盖已有目标。默认目录为 `instance/backups`。
备份完成后会检查 `integrity_check`、外键、各业务表数量和工单状态与记录一致性。
核对信息还包含账户身份/启停/宿舍、工单学生/负责人/状态/版本以及审计日志数量。

## 停服恢复

恢复前必须停止通过 `run.py` 启动的服务。服务进程和恢复工具共用操作系统文件锁：
同一数据库有服务在用时，恢复会拒绝执行。发现 `-wal`、`-shm` 或 `-journal`旁车文件时也拒绝替换。

```powershell
# 先在运行服务的窗口按 Ctrl+C
.\.venv\Scripts\python.exe manage.py --database instance/dormitory.sqlite3 restore instance/backups/manual-时间戳.sqlite3
.\.venv\Scripts\python.exe manage.py check
```

替换前将当前文件复制到 `instance/backups/before-restore-时间戳.sqlite3`，即使当前文件损坏也保留原始副本；从新文件恢复并重复一致性核对，核对失败时不替换目标。
恢复成功后清除备份内所有旧会话，要求用户重新登录。审计记录和全部业务数据随数据库快照恢复。

## 升级与保管

首次检测到 M2、M3 或会话/审计表尚未创建时，应用先创建带时间戳的升级前备份，再追加表、索引或 `room_id`字段。
迁移保留原账号ID、密码摘要、资料和工单；已存在的旧客户端会话不会续用。

备份包含宿舍、申请人联系方式和工单说明。应限制 Windows 用户目录文件权限，备份文件复制到其他位置时按同等级隐私数据保管。
公开仓库不存放本地数据库、密钥或备份。恢复演练仅验证恢复点的数据；快照后的新数据不包含在旧备份中。

## 本机运行锁的范围

推荐通过 `start.ps1`或`python run.py`启动。内置锁可协调这些受支持的本机操作；直接通过 `flask run`、其他 Python 进程或外部 SQLite 工具访问数据库不参与应用锁。
若自行运行其他访问者，恢复前需自行确认它们已停止并完成 SQLite 检查点。
