from django.db import models

GROUP_NAME = "Analytics Admin"


class Dashboard(models.Model):
    """No table; only carries the dashboard permission."""

    class Meta:
        managed = False
        default_permissions = ()
        permissions = [("view_dashboard", "Can view the analytics dashboard")]

    def __str__(self):
        return "Analytics dashboard"
