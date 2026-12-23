"""產生配置下發用的 SSH 金鑰（已經有就不動）. Runs once in compose before the fake hosts start.

    python manage.py ensure_ssh_key /var/lib/xcmdb/ssh/id_ed25519 --export-public /var/lib/xcmdb/ssh-public/authorized_keys

Writes the private key (0600) and `<path>.pub`; `--export-public` also copies the public key to a
separate place (a volume only the hosts mount), so the private key never leaves the worker's volume.
No ssh-keygen needed in the image.
"""

import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.conf import settings
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "產生配置下發用的 SSH 金鑰（已經有就不動）"

    def add_arguments(self, parser):
        parser.add_argument("path", nargs="?", default=None, help="預設 CONFIG_SSH_KEY_FILE")
        parser.add_argument("--export-public", default=None, help="把公鑰也寫到這裡（給主機的 authorized_keys）")

    def handle(self, *args, **opts):
        path = Path(opts["path"] or settings.CONFIG_SSH_KEY_FILE)
        pub = path.with_name(path.name + ".pub")
        if path.exists() and pub.exists():
            self.stdout.write(f"金鑰已經存在：{path}")
            self._export(pub, opts["export_public"])
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        key = Ed25519PrivateKey.generate()
        private = key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH, serialization.NoEncryption()
        )
        public = key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(private)
        pub.write_bytes(public + b" xcmdb-config-push\n")
        pub.chmod(0o644)
        self.stdout.write(self.style.SUCCESS(f"已產生配置下發金鑰：{path}（公鑰 {pub}）"))
        self._export(pub, opts["export_public"])

    def _export(self, pub: Path, target: str | None) -> None:
        if not target:
            return
        out = Path(target)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(pub.read_bytes())
        out.chmod(0o644)
        self.stdout.write(f"公鑰已寫到 {out}")
