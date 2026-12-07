# M1 用户权限模块

## 职责

M1提供学生、工人、管理员三类身份的登录、退出和服务端角色解析，所有受保护模块只从服务端会话取得操作者身份。管理员可建立账号、维护姓名和学生宿舍、启停账号。账号首次创建时指定身份，后续不可更改；M2独立维护宿舍与类别，M3/M4执行工单业务。

## 关键接口与文件

| 文件 | 职责 |
|---|---|
| `app/auth.py` | 凭据检查、服务端会话、登录保护和退出撤销 |
| `app/account_service.py` | AccountService：账户校验、创建、维护、启停和保护规则 |
| `app/accounts.py` | 管理员账户和日志页面 |
| `app/audit.py` | 账户、资料和操作结果日志，不记录凭据或表单正文 |
| `app/db.py` | SQLite结构及旧版增量迁移 |
| `app/security.py` | CSRF令牌比较及写请求保护 |
| `app/__init__.py` | 安全密钥、响应头、应用工厂 |
| `tests/test_auth.py`、`tests/test_accounts.py` | 登录、权限、会话撤销及账户管理验证 |

| 设计接口 | 实现 | 约束 |
|---|---|---|
| `M1.saveAccount(C,input)` | `AccountService.save_account()` | 登录名唯一，创建指定角色；姓名与账号1～50字，学生关联有效宿舍，初始密码1～128字 |
| `M1.setEnabled(C,userId,flag)` | `AccountService.set_enabled()` | 有未完成责任工单工人不能停用，至少一个启用管理员；停用时删除该用户所有服务端会话 |
| 登录 | `auth.login()` | 校验密码摘要、启用状态，签发随机会话标识 |
| 退出 | `auth.logout()` | 服务端删除会话记录后清理Cookie |

## 凭据和会话

密码使用 Werkzeug 带盐 scrypt 摘要；数据库和审计表不保存明文密码。浏览器Cookie包含签名的随机 opaque token；`auth_session`只保存其 SHA-256 摘要、账户和到期时间，默认有效8小时。角色、启停和会话有效性在每个请求中从数据库读取。退出和停用会撤销服务端记录；重新启用后旧 Cookie 也无法恢复权限。

Cookie默认HttpOnly、SameSite=Lax。服务绑定本机回环地址；跨网络 HTTPS 部署需设置 `COOKIE_SECURE=1`。首次本地运行随机生成并保存 `instance/secret_key`，也可通过 `SECRET_KEY`环境变量提供密钥。

所有POST、PUT、PATCH、DELETE表单校验会话CSRF令牌。业务响应不缓存，设置禁止嵌框和MIME嗅探响应头；请求体上限64KiB。

## 账户与管理日志

管理员可创建三种角色，维护登录名、姓名及学生宿舍；角色不可修改，不提供物理删除。只有管理员可进入账户管理。停用工人前在事务内检查是否存在维修中或待确认工单；停用最后一个启用管理员会被拒绝。

启停、创建、编辑、宿舍/类别维护会写 `audit_log`；已登录用户的被拒绝写请求也记录对象和HTTP结果。日志中不写密码、联系电话、表单正文或故障描述；仅管理员可分页读取。

账户操作、工单操作和停用资格检查统一采用 SQLite `BEGIN IMMEDIATE`，与工人接取形成串行化写入；避免停用检查与接单竞争造成资格绕过。

## 独立运行

在项目根目录运行 `start.ps1` 或 `python run.py`，使用README中的演示账户；管理员可在“账号管理”创建演示用其他账户。本机演示不连接外部认证系统。
