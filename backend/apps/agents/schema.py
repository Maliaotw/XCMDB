from drf_spectacular.extensions import OpenApiAuthenticationExtension


class AgentSignatureScheme(OpenApiAuthenticationExtension):
    target_class = "apps.agents.auth.AgentSignatureAuthentication"
    name = "agentSignature"

    def get_security_definition(self, auto_schema):
        return {
            "type": "apiKey",
            "in": "header",
            "name": "X-XCMDB-Signature",
            "description": (
                "Agent 專用：X-XCMDB-Agent（key id）、X-XCMDB-Timestamp（Unix 秒）、X-XCMDB-Nonce、"
                "X-XCMDB-Signature = HMAC-SHA256(secret, METHOD\\nPATH\\nTIMESTAMP\\nNONCE\\nsha256(body))。"
                "同一個 nonce 只收一次；時間戳差超過 5 分鐘拒收。"
            ),
        }
