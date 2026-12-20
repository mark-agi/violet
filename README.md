# Violet

给支持 Agent Skills 的 AI 一个跨设备找回工作进度的入口。记忆、项目索引和每日记录留在你自己的 Google Drive，仓库只提供通用技能与本机工具。

## 对 AI 说

> 从 GitHub 的 mark-agi/violet 安装 violet 目录里的技能。使用我已经连接并指定的私人 Google Drive。核实唯一的 VIOLET_HOME.json 及归属后，先只读，告诉我最近在做的项目、证据日期和下一步。每轮检索，换设备要重新核对。不要用其他账号创建替代库。

支持技能的客户端可将本仓库的 `violet/` 复制到自己的技能目录。Codex 可以使用 `$skill-installer` 安装 `https://github.com/mark-agi/violet/tree/main/violet`。重新加载技能后输入 `$violet`。纯对话客户端可以参照 [工作区指令](violet/references/hosts.md) 和 [技能正文](violet/SKILL.md) 设置。称呼 Violet 是提示语，宿主控制实际触发和可用工具。

## 首次连接

1. 连接有权读取对应目录的 Google Drive 账号。检查是本人所有且未共享的私有目录。已有库直接绑定，切勿重复创建。
2. 若从零开始，在该目录中新建普通文件 `AGENTS.md`（称呼、风格和合作习惯）、`MEMORY.md`（已确认的长期事实）和 `VIOLET_HOME.json`。用本机 `python3 -c "import uuid; print(uuid.uuid4())"` 生成随机 UUID，把标记写为 `{"schema":1,"vault_id":"替换为你的UUID"}`。将账号、目录 ID 和 UUID 留在可信宿主设置内。UUID 只标识目录，访问权仍由 Google 管理。
3. 可将本人确认的稳定偏好保存在同一目录的 `PREFERENCES.md`。先试读，再启用本机记录与定时任务。按设备建目录。已有同步器优先复用。授权写入、定时运行和聊天导出是独立能力。缺少相应能力时，技能只能做可用部分。

## 本机工具

Python 3.9+，无需第三方包。脚本只访问绑定的本地同步副本。使用 [接入说明](violet/references/hosts.md) 查看命令和卸载方法。每轮可查询少量索引和最近 7 天已审阅记录，默认最多检查 32 个设备目录条目、返回 5 条。日记工具生成当日回执并检查前 7 天的待归档输入。它不会读取整机历史、获得 Google 凭据或把内容直接上传。确认云端回读后才算同步完成。

## 验证

在仓库根目录运行 `python3 -B -m unittest discover -s tests -v`。测试使用临时目录与模拟调度器，不会安装服务。实际部署需在目标系统检查定时任务，执行一次恢复及断网测试。
