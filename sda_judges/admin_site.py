from django.contrib.admin import AdminSite


REGISTRY_ADMIN_GROUPS = [
    (
        "Profily",
        [
            "JudgeProfile",
            "JudgeProfileMergeAlias",
            "JudgeProfileMergeIgnore",
            "Complaint",
        ],
    ),
    (
        "Akreditácie",
        [
            "AccreditationCycle",
            "AccreditationEvent",
            "AccreditationProposal",
            "AccreditationReviewCase",
            "AssessorAuthorization",
            "JudgeAccreditationMilestone",
        ],
    ),
    (
        "Spätné väzby a importy",
        [
            "Tournament",
            "AdjudicatorAssessment",
            "TeamFeedback",
            "Feedback",
            "FeedbackAnswer",
            "ImportEvent",
        ],
    ),
    (
        "Aktivita",
        [
            "JudgeActivityTournament",
            "JudgeActivityStat",
            "JudgeActivityRoundRecord",
            "JudgeActivityImportEvent",
        ],
    ),
    (
        "Účty a nastavenia",
        [
            "UserTwoFactorConfig",
            "VerifiedEmailIdentity",
            "UserJudgeProfileClaim",
            "AccountVerificationChallenge",
            "RegistrySiteSettings",
        ],
    ),
]


class SDAAdminSite(AdminSite):
    site_header = "SDA rozhodcovská databáza"
    site_title = "SDA administrácia"
    index_title = "Administrácia"

    def get_app_list(self, request, app_label=None):
        app_list = super().get_app_list(request, app_label)
        registry_app = next(
            (app for app in app_list if app["app_label"] == "registry"),
            None,
        )
        if registry_app is None:
            return app_list

        grouped_apps = self._registry_group_apps(registry_app)
        return [
            *(app for app in app_list if app["app_label"] != "registry"),
            *grouped_apps,
        ]

    def _registry_group_apps(self, registry_app):
        visible_models = {
            model["object_name"]: model for model in registry_app["models"]
        }
        grouped_apps = []

        for index, (name, model_names) in enumerate(REGISTRY_ADMIN_GROUPS):
            models = [
                visible_models.pop(model_name)
                for model_name in model_names
                if model_name in visible_models
            ]
            if models:
                grouped_apps.append(
                    self._registry_group_app(registry_app, index, name, models)
                )

        if visible_models:
            grouped_apps.append(
                self._registry_group_app(
                    registry_app,
                    len(REGISTRY_ADMIN_GROUPS),
                    "Ostatné",
                    list(visible_models.values()),
                )
            )
        return grouped_apps

    @staticmethod
    def _registry_group_app(registry_app, index, name, models):
        return {
            **registry_app,
            "name": name,
            "app_label": f"registry_group_{index}",
            "models": sorted(models, key=lambda model: model["name"]),
        }
