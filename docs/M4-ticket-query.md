# M4 工单查询

`TicketQueryService` 位于 `app/ticket_service.py`，复用同一工单权限规则，避免列表与详情的授权不一致。
`list_tickets(scope, page=1, size=20, status="", ticket_id=None)` 返回 items、total、page、size。
`get_ticket(id)` 返回受控详情、完工确认记录及历史。SQL 位于 `app/ticket_repository.py`。

- 学生只能使用 mine；工人使用 mine 或 available；管理员使用 all。
- 状态为六个业务枚举之一（待接取、维修中、待确认、已完成、已撤回、已驳回）或空；size 限制 1～50；页码和编号均校验边界。
- 编号及状态过滤与身份条件使用 AND 组合，不能通过搜索跨越权限范围；参数使用 SQL 占位符。
- 列表没有学生姓名、电话、详细描述。工人接取前详情也不返回这些字段或含学生姓名的历史。
- 学生、当前负责工人及管理员可查看工单过程，按 occurred_at、id 稳定排序；同内容操作重放不增加事件。
- 不存在和越权返回同样的中文提示与 404，不暴露工单是否存在。
- 界面地址：GET /tickets（scope、status、ticket_id、page、size），GET /tickets/<id>。
- 分页链接保留编号、状态、范围及每页条数；状态时间按北京时间显示。
