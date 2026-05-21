from django.contrib.admin.apps import AdminConfig


class SDAAdminConfig(AdminConfig):
    default_site = "sda_judges.admin_site.SDAAdminSite"
