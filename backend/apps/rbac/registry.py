"""Permission codes live in code, so the UI, the API and the tests share one list.

`post_migrate` syncs them (and the built-in roles) into the database.
"""

PERMISSIONS: list[tuple[str, str, str]] = [
    # code, name, group
    ("resource.view", "檢視資源", "資源"),
    ("resource.change", "新增與修改資源（含指派業務線）", "資源"),
    ("resource.delete", "刪除資源", "資源"),
    ("idc.view", "檢視機房與機櫃", "機房"),
    ("idc.change", "管理機房與機櫃", "機房"),
    ("business.view", "檢視業務線", "業務線"),
    ("business.change", "管理業務線節點", "業務線"),
    ("rbac.view", "檢視角色與授權", "權限"),
    ("rbac.change", "管理角色與授權", "權限"),
    ("job.view", "檢視採集來源、任務與變更紀錄", "採集"),
    ("job.run", "觸發與取消採集任務", "採集"),
    ("collect.change", "管理採集來源與歸屬規則", "採集"),
    ("audit.view", "檢視稽核紀錄", "稽核"),
    ("request.view", "檢視申請單與審批", "申請"),
    ("vm.request", "送出 VM 申請", "申請"),
    ("approval.decide", "核准或駁回申請", "申請"),
    ("config.view", "檢視配置模板、可下發主機與下發紀錄", "配置"),
    ("config.edit", "管理配置模板、變數覆蓋與可下發主機", "配置"),
    ("config.push", "下發配置（dry-run 與正式）", "配置"),
    ("agent.view", "檢視 agent、負載、進程與監聽埠", "Agent"),
    ("agent.manage", "註冊與撤銷 agent 金鑰", "Agent"),
]

CODES = {code for code, _, _ in PERMISSIONS}

BUILTIN_ROLES: dict[str, dict] = {
    "admin": {
        "name": "管理員",
        "description": "所有權限。綁在公司節點就是平台管理員。",
        "permissions": sorted(CODES),
    },
    "ops": {
        "name": "維運",
        "description": "看與改綁定範圍內的資源、觸發採集；不能管權限。",
        "permissions": [
            "resource.view",
            "resource.change",
            "idc.view",
            "business.view",
            "job.view",
            "job.run",
            "request.view",
            "vm.request",
            "config.view",
            "config.edit",
            "config.push",
            "agent.view",
            "agent.manage",
        ],
    },
    "viewer": {
        "name": "唯讀稽核",
        "description": "只能看；綁在公司節點就是全公司唯讀稽核。",
        "permissions": [
            "resource.view",
            "idc.view",
            "business.view",
            "rbac.view",
            "audit.view",
            "job.view",
            "request.view",
            "config.view",
            "agent.view",
        ],
    },
}
