# 岗位发现与开招提醒

录入公司招聘来源，检查新增或重新开放的岗位，按地点和职位条件筛选。

在「公司与岗位 → 可投岗位」展开一条记录的「岗位能力差距分析」。默认使用该岗位的摘要、资格和到岗条件。可临时粘贴完整岗位要求，用逗号分隔补充识别词，再点「重新分析」。切换页面、筛选或刷新会重置临时文本。

对照「资料与填表」已保存的项目、实习、工作、校园经历、项目简介和技能栏。按原词和常见别名匹配，保留相关经历原句。先看必备，再看一般和加分项，同级先补未见证据的要求，再补仅提及的技能。识别结果只供核对，复杂并列、否定、年限和资格须对照原文。分析在本机完成，不保存结果，不发起投递。

正式版下载页中名称带 `discovery` 的 ZIP 收录下面列出的源码、资料和测试。运行整个工作台请下载同版本的完整包。[下载 1.0.2](https://github.com/yirenyinjiuzui/Jobwork/releases/tag/v1.0.2)

[待投递只读来源接口与虚构验收](../../docs/PENDING-APPLICATIONS.md)

## 打包范围

- [discovery.py](../../discovery.py)
- [location_review.py](../../location_review.py)
- [server.py](../../server.py)
- [pending_queue.py](../../pending_queue.py)
- [workbench.py](../../workbench.py)
- [web/app.js](../../web/app.js)
- [web/index.html](../../web/index.html)
- [web/style.css](../../web/style.css)
- [check-sources-windows.cmd](../../check-sources-windows.cmd)
- [skills/job-workbench-review/](../../skills/job-workbench-review/)
- [docs/SOURCES.md](../../docs/SOURCES.md)
- [docs/SOURCE-VERIFICATION.md](../../docs/SOURCE-VERIFICATION.md)
- [docs/JOB-IDENTITY.md](../../docs/JOB-IDENTITY.md)
- [docs/LOCATION-REVIEW.md](../../docs/LOCATION-REVIEW.md)
- [tests/test_ui.mjs](../../tests/test_ui.mjs)
- [tests/mock_dom.mjs](../../tests/mock_dom.mjs)
- [tests/test_discovery.py](../../tests/test_discovery.py)
- [tests/test_job_identity.py](../../tests/test_job_identity.py)
- [tests/test_location_review.py](../../tests/test_location_review.py)
- [tests/test_source_verification.py](../../tests/test_source_verification.py)
- [docs/PENDING-APPLICATIONS.md](../../docs/PENDING-APPLICATIONS.md)
- [tests/test_pending_queue.py](../../tests/test_pending_queue.py)
- [tests/test_dashboard_focus.mjs](../../tests/test_dashboard_focus.mjs)
