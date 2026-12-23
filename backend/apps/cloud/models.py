"""雲端鏈：雲帳號 → Region → VPC → 雲主機、雲資料庫. Phase 1 only stores; collectors come in phase 2."""

from django.db import models

from apps.inventory.models import Resource, ResourceKind


class Provider(models.TextChoices):
    AWS = "aws", "AWS"
    ALIYUN = "aliyun", "阿里雲"


class CloudAccount(models.Model):
    provider = models.CharField("雲廠商", max_length=16, choices=Provider.choices)
    name = models.CharField("名稱", max_length=64)
    account_id = models.CharField("帳號 ID", max_length=64)
    # Credentials are never stored here; phase 2 reads them from env / secret store.

    class Meta:
        verbose_name = "雲帳號"
        verbose_name_plural = "雲帳號"
        ordering = ["provider", "name"]
        constraints = [models.UniqueConstraint(fields=["provider", "account_id"], name="uniq_cloud_account")]

    def __str__(self) -> str:
        return f"{self.get_provider_display()} {self.name}"


class CloudRegion(models.Model):
    account = models.ForeignKey(CloudAccount, on_delete=models.CASCADE, related_name="regions")
    code = models.CharField("Region", max_length=32)
    name = models.CharField("名稱", max_length=64, blank=True)

    class Meta:
        verbose_name = "Region"
        verbose_name_plural = "Region"
        ordering = ["account_id", "code"]
        constraints = [models.UniqueConstraint(fields=["account", "code"], name="uniq_region_per_account")]

    def __str__(self) -> str:
        return self.code


class VPC(models.Model):
    region = models.ForeignKey(CloudRegion, on_delete=models.CASCADE, related_name="vpcs")
    vpc_id = models.CharField("VPC ID", max_length=64)
    name = models.CharField("名稱", max_length=64, blank=True)
    cidr = models.CharField("CIDR", max_length=43)

    class Meta:
        verbose_name = "VPC"
        verbose_name_plural = "VPC"
        ordering = ["region_id", "vpc_id"]
        constraints = [models.UniqueConstraint(fields=["region", "vpc_id"], name="uniq_vpc_per_region")]

    def __str__(self) -> str:
        return self.name or self.vpc_id


class CloudInstance(Resource):
    KIND = ResourceKind.CLOUD_INSTANCE

    region = models.ForeignKey(CloudRegion, on_delete=models.PROTECT, related_name="instances")
    vpc = models.ForeignKey(VPC, null=True, blank=True, on_delete=models.SET_NULL, related_name="instances")
    instance_id = models.CharField("實例 ID", max_length=64)
    instance_type = models.CharField("規格", max_length=64)
    public_ip = models.GenericIPAddressField("公網 IP", null=True, blank=True)
    state = models.CharField("狀態", max_length=32, default="running")
    zone = models.CharField("可用區", max_length=32, blank=True)

    class Meta:
        verbose_name = "雲主機"
        verbose_name_plural = "雲主機"
        constraints = [models.UniqueConstraint(fields=["region", "instance_id"], name="uniq_instance_per_region")]

    def save(self, *args, **kwargs):
        self.source = self.region.account.provider
        super().save(*args, **kwargs)


class CloudDatabase(Resource):
    KIND = ResourceKind.CLOUD_DATABASE

    region = models.ForeignKey(CloudRegion, on_delete=models.PROTECT, related_name="databases")
    vpc = models.ForeignKey(VPC, null=True, blank=True, on_delete=models.SET_NULL, related_name="databases")
    db_id = models.CharField("資料庫 ID", max_length=64)
    engine = models.CharField("引擎", max_length=32)
    engine_version = models.CharField("版本", max_length=32, blank=True)
    db_class = models.CharField("規格", max_length=64)
    endpoint = models.CharField("連線位址", max_length=255, blank=True)

    class Meta:
        verbose_name = "雲資料庫"
        verbose_name_plural = "雲資料庫"
        constraints = [models.UniqueConstraint(fields=["region", "db_id"], name="uniq_db_per_region")]

    def save(self, *args, **kwargs):
        self.source = self.region.account.provider
        super().save(*args, **kwargs)
