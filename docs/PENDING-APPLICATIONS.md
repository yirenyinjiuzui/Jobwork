# 总览 → 待投递（只读接口 v1）

工作台不接管实习台账，也不从其内部文件推断数据。由原有本机适配器提供一个**只读视图**，不是第二份手工维护台账。在总览点击「待投递」查看原来源及稳定编号，只有明确放行、材料齐、来源有效且身份无冲突的岗位显示「继续办理」。点击时重新读来源；这一步只是核对、选择原岗位，尚未准备邮件或提交申请。没有来源时不显示演示岗位。

## 最小对接协议

使用 `--pending-queue <JSON 文件>` 启动工作台，或在启动环境中设置 `JOBWORK_PENDING_QUEUE`。未配置时关闭连接，不扫描目录，不自动加载任何文件。适配器根据**原台账**原子地发布当前完整视图；状态不能从文件名、职位标题或网站是否可访问推断。断开、无法校验或来源不明时撤回文件或将相关岗位的 `source_valid` 置为 false。发布文件只需要下面的字段，不含简历正文、邮箱、凭据或联系人信息。

虚构夹具：

```json
{
  "version": 1,
  "source": "DEMO",
  "roles": [
    {"id":"K01","identity":"demo-1","company":"Fictional Lab","title":"AI Intern","status":"ready","materials_ready":true,"source_valid":true},
    {"id":"K02","identity":"demo-2","company":"Fictional Lab","title":"Data Intern","status":"in_progress","materials_ready":true,"source_valid":true},
    {"id":"K03","identity":"demo-3","company":"Fictional Lab","title":"Software Intern","status":"done","materials_ready":true,"source_valid":true},
    {"id":"K04","identity":"demo-4","company":"Fictional Lab","title":"Automation Intern","status":"ready","materials_ready":false,"source_valid":true}
  ]
}
```

- `source`：原清单的稳定来源命名空间，不用易变文件路径。 `id`：该来源内唯一且不可复用的原编号，不能是显示行号。 `identity`：原方确认的、每个真实岗位唯一且不可变的身份标识；身份不明确时留空。原方不得重用编号或身份；缺失的真实身份须人工核对。
- `status`：`ready` 表示原方已明确放行，`in_progress` 在办，`done` 已办，`paused` 暂缓，其他值均待核。只有布尔值 true 的 `materials_ready`、`source_valid` 可通过。缺失、异常、重复编号/身份均不放行。
- JSON 最大 2 MiB、10000 行；标识和显示文本须为非空、无首尾空格的可打印字符串（最多 255 字符）。读接口只投影必要字段；重复 JSON 属性、无效格式或读失败时整个来源不可用。工作台进程内记住已读编号和身份指纹，发现换号/身份、公司或职位变化即阻止继续，不写任何本地表。跨程序重启的历史身份冲突必须由原方保证（本模块没有持久化副本）；后续真实入口须在办理前由原方再次核对，不可单凭缓存的放行标记提交。
- `GET /api/pending-applications` 仅由本地服务读取，返回可用性、来源、行、可继续与阻止原因；无 POST 入口。刷新读取源文件，不修改源文件、岗位或投递台账。此次仅交付只读选择入口，附件/收件人核对、邮件草稿和真正同步将在后续独立工作完成。

## 独立验收

将虚构 JSON 保存到源码树之外的临时文件；运行 `python launch.py --data <新临时数据库路径> --pending-queue <虚构JSON路径> --port 0 --interval 0 --no-browser`，打开终端输出的本机地址。无需安装或使用真实资料。

1. 总览点待投递，四岗仅 K01 可继续；K02/K03/K04 分别标在办、已办、材料不齐。点 K01，只显示已核对原岗，投递追踪仍无记录。
2. 原文件把 K01 改为 done。即便页面还留有先前的继续按钮，点击也不得继续；刷新两次仍四岗、零可继续、不新增投递记录。
3. 恢复 K01 的 ready 但改变其身份；刷新仍被阻止。移走文件/损坏 JSON 后刷新：清空列表、无可继续；不要展示旧放行状态。
4. 另用虚构重复编号、重复身份、未知身份、暂缓、失效来源等验证。未配置来源不显示任何演示岗位。保留原有总览、投递和资料页面行为。
