# 账号管理与会话

M1 管理端位于 `app/accounts.py`、`app/account_service.py`，共用 M2 的资料读取与事务基础。
浏览器入口为 `/accounts`、`/accounts/new`、`/accounts/<id>/edit`、`POST /accounts/<id>/enabled`、`/accounts/audit`。
`save_account` 与 `set_enabled` 对应设计中的 M1.saveAccount 和 M1.setEnabled，返回 code、message、data。

- 仅启用的管理员可创建或维护三类账号。账号与姓名长度 1～50，登录名唯一，初始密码必填（1～128 字符），带盐哈希保存。
- 创建时确定身份，维护时身份不可修改；学生必须关联有效宿舍，非学生不能关联学生宿舍。已有停用宿舍关联可保留。
- 不提供账号物理删除，不覆盖工单历史。账号维护不接受更换已存在账号密码的表单参数。
- 在同一 SQLite 写事务内复核管理员与目标账号。存在维修中或待确认工单的工人禁止停用，最后一个启用管理员禁止停用。
- 停用账号时删除其全部服务端会话；重新启用也不能恢复旧会话。服务端短事务避免账号停用与工单接取同时绕过检查。
- 登录 Cookie 只含随机会话标识等非业务数据；auth_session 保存标识的 SHA-256 摘要及到期时间。默认会话 8 小时，可通过配置调整。
- 退出在服务端删除当前会话记录；重放退出前的 Cookie 也无法登录。Cookie 使用 HttpOnly、SameSite=Lax，跨网络 HTTPS 部署需启用 Secure。
- 首次本地运行自动生成随机签名密钥，保存在忽略提交的 instance/secret_key；可用 SECRET_KEY 环境变量覆盖。
- 登录、退出和写表单均执行 CSRF 校验。业务页禁止浏览器缓存，加入禁止嵌入及内容类型保护。
- 账号与资料成功操作在同一事务写入 audit_log；已登录用户的被拒绝写请求记录对象、操作及 HTTP 结果，表单正文、密码及电话不写入管理日志。
- 八张业务表保持原设计；auth_session、audit_log 是满足会话撤销和管理日志需求的两张技术支持表。
