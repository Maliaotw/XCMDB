# 配置下發與 agent 的假主機：sshd + python3（Ansible 要用）+ nginx（nginx 範例模板的目錄）+ xcmdb-agent。
# 不是真的伺服器，不花錢；`docker compose` 開 5 台，Ansible 真的用 SSH 對它們跑 playbook，
# agent 真的從容器裡回報負載、進程和監聽埠。Build context is the repo root (it copies agent/).
FROM alpine:3.22
RUN apk add --no-cache openssh-server python3 nginx py3-psutil py3-httpx \
 && ssh-keygen -A \
 && sed -i 's/^root:!/root:*/' /etc/shadow \
 && mkdir -p /root/.ssh /etc/ssh/sshd_config.d && chmod 700 /root/.ssh \
 && printf 'PermitRootLogin prohibit-password\nPasswordAuthentication no\nInclude /etc/ssh/sshd_config.d/*.conf\n' > /etc/ssh/sshd_config.head \
 && cat /etc/ssh/sshd_config >> /etc/ssh/sshd_config.head && mv /etc/ssh/sshd_config.head /etc/ssh/sshd_config
COPY agent/xcmdb_agent /opt/xcmdb-agent/xcmdb_agent
COPY deploy/fakehost/entrypoint.sh /entrypoint.sh
EXPOSE 22
HEALTHCHECK --interval=2s --timeout=3s --retries=30 CMD nc -z 127.0.0.1 22
ENTRYPOINT ["/entrypoint.sh"]
