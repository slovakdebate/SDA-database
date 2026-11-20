import json
import re

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordChangeForm, PasswordResetForm
from django.contrib.auth import password_validation
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.translation import gettext, gettext_lazy as _

from .models import Complaint, Feedback, JudgeProfile, Tournament, VerifiedEmailIdentity
from .services import find_profiles_by_emails, normalize_email


class TwoFactorCodeForm(forms.Form):
    code = forms.CharField(
        label=_("Overovací kód"),
        min_length=6,
        max_length=6,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "one-time-code",
                "inputmode": "numeric",
                "pattern": "[0-9]*",
                "placeholder": "123456",
            }
        ),
    )

    def clean_code(self):
        code = "".join(self.cleaned_data["code"].split())
        if not code.isdigit():
            raise forms.ValidationError(_("Kód musí obsahovať iba číslice."))
        return code


class AccountProfileForm(forms.ModelForm):
    class Meta:
        model = get_user_model()
        fields = ["username", "first_name", "last_name"]
        labels = {
            "username": _("Prihlasovacie meno"),
            "first_name": _("Meno"),
            "last_name": _("Priezvisko"),
        }
        widgets = {
            "username": forms.TextInput(attrs={"autocomplete": "username"}),
            "first_name": forms.TextInput(attrs={"autocomplete": "given-name"}),
            "last_name": forms.TextInput(attrs={"autocomplete": "family-name"}),
        }

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if (
            get_user_model()
            .objects.exclude(pk=self.instance.pk)
            .filter(username__iexact=username)
            .exists()
        ):
            raise forms.ValidationError(_("Toto prihlasovacie meno už používa iný účet."))
        return username

class RegistrationEmailForm(forms.Form):
    email = forms.EmailField(
        label=_("Email"),
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )


class RegistrationPasswordForm(forms.Form):
    password1 = forms.CharField(
        label=_("Heslo"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label=_("Heslo ešte raz"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    def clean(self):
        cleaned_data = super().clean()
        password1 = cleaned_data.get("password1")
        password2 = cleaned_data.get("password2")
        if password1 and password2 and password1 != password2:
            self.add_error("password2", _("Heslá sa nezhodujú."))
        if password1:
            password_validation.validate_password(password1)
        return cleaned_data


class EmailChangeRequestForm(forms.Form):
    email = forms.EmailField(
        label=_("Nový email účtu"),
        widget=forms.EmailInput(attrs={"autocomplete": "email"}),
    )
    current_password = forms.CharField(
        label=_("Aktuálne heslo"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
        help_text=_("Zmena emailu umožňuje obnovu hesla, preto ju potvrď heslom."),
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_current_password(self):
        password = self.cleaned_data.get("current_password", "")
        if not self.user.check_password(password):
            raise forms.ValidationError(_("Heslo nie je správne."))
        return password

    def clean_email(self):
        email = self.cleaned_data["email"].strip()
        normalized = normalize_email(email)
        user_model = get_user_model()
        if VerifiedEmailIdentity.objects.exclude(user=self.user).filter(
            normalized_email=normalized
        ).exists() or user_model.objects.exclude(pk=self.user.pk).filter(
            email__iexact=email
        ).exists():
            raise forms.ValidationError(_("Tento email už používa iný účet."))
        return email


class VerifiedEmailPasswordResetForm(PasswordResetForm):
    def get_users(self, email):
        normalized = normalize_email(email)
        identities = VerifiedEmailIdentity.objects.select_related("user").filter(
            normalized_email=normalized
        )
        for identity in identities:
            user = identity.user
            if user.is_active and user.has_usable_password():
                yield user


class AccountPasswordChangeForm(PasswordChangeForm):
    old_password = forms.CharField(
        label=_("Aktuálne heslo"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "current-password"}),
    )
    new_password1 = forms.CharField(
        label=_("Nové heslo"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    new_password2 = forms.CharField(
        label=_("Nové heslo ešte raz"),
        strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )


class JudgeMergeForm(forms.Form):
    target_public_id = forms.UUIDField(label=_("UUID cieľového profilu"))

    def __init__(self, *args, source_judge=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.source_judge = source_judge
        self.fields["target_public_id"].widget.attrs.update(
            {"placeholder": _("Vlož UUID cieľového profilu")}
        )

    def clean_target_public_id(self):
        target_public_id = self.cleaned_data["target_public_id"]
        try:
            target = JudgeProfile.objects.get(public_id=target_public_id)
        except JudgeProfile.DoesNotExist as exc:
            raise forms.ValidationError(_("Cieľový profil neexistuje.")) from exc
        if self.source_judge and target.pk == self.source_judge.pk:
            raise forms.ValidationError(_("Vyber iný cieľový profil."))
        self.cleaned_data["target"] = target
        return target_public_id


class JudgeProfileForm(forms.ModelForm):
    additional_emails_text = forms.CharField(
        label=_("Ďalšie emaily"),
        required=False,
        widget=forms.Textarea(
            attrs={
                "rows": 4,
                "placeholder": _("Jeden email na riadok, prípadne oddelené čiarkou"),
            }
        ),
        help_text=_("Primárny email sem netreba pridávať."),
    )

    class Meta:
        model = JudgeProfile
        fields = [
            "name",
            "primary_email",
            "additional_emails_text",
            "external_id",
            "active",
            "accreditation_status",
            "notes",
        ]
        labels = {
            "name": _("Meno"),
            "primary_email": _("Primárny email"),
            "external_id": _("Zdrojové ID (technické)"),
            "active": _("Aktivita profilu"),
            "accreditation_status": _("Stav akreditácie"),
            "notes": _("Poznámky"),
        }
        help_texts = {
            "external_id": _(
                "Technický identifikátor zo zdrojových importov. "
                "Bežne ho neupravuj manuálne."
            ),
        }
        widgets = {
            "name": forms.TextInput(attrs={"placeholder": _("Meno a priezvisko")}),
            "primary_email": forms.EmailInput(attrs={"placeholder": "email@example.com"}),
            "external_id": forms.TextInput(attrs={"placeholder": _("Zdrojové ID")}),
            "notes": forms.Textarea(
                attrs={"rows": 6, "placeholder": _("Interné poznámky k profilu")}
            ),
        }

    def __init__(self, *args, can_decide=True, **kwargs):
        super().__init__(*args, **kwargs)
        if not can_decide:
            # Suspending or restoring is otherwise done through a review case.
            self.fields.pop("accreditation_status", None)
        additional_emails = self.instance.additional_emails if self.instance.pk else []
        self.fields["additional_emails_text"].initial = "\n".join(
            additional_emails or []
        )

    def clean_additional_emails_text(self):
        value = self.cleaned_data.get("additional_emails_text", "")
        raw_emails = [item.strip() for item in re.split(r"[\n,]+", value) if item.strip()]
        email_field = forms.EmailField()
        primary_email = (self.cleaned_data.get("primary_email") or "").strip().casefold()
        emails = []
        seen = set()
        for raw_email in raw_emails:
            email = email_field.clean(raw_email)
            key = email.casefold()
            if key == primary_email or key in seen:
                continue
            seen.add(key)
            emails.append(email)
        return emails

    def clean_external_id(self):
        return self.cleaned_data.get("external_id") or None

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.additional_emails = self.cleaned_data["additional_emails_text"]
        if commit:
            instance.save()
            self.save_m2m()
        return instance


class JudgeProfileCreateForm(JudgeProfileForm):
    def __init__(self, *args, can_decide=False, **kwargs):
        super().__init__(*args, can_decide=can_decide, **kwargs)
        if not can_decide:
            # A starting level above 0 is an accreditation decision.
            self.fields.pop("accreditation_level", None)

    class Meta(JudgeProfileForm.Meta):
        fields = JudgeProfileForm.Meta.fields + ["accreditation_level"]
        labels = {
            **JudgeProfileForm.Meta.labels,
            "accreditation_level": _("Stupeň akreditácie"),
        }
        help_texts = {
            **JudgeProfileForm.Meta.help_texts,
            "accreditation_level": _("Stupeň, na ktorom profil v registri začína."),
        }

    def clean(self):
        cleaned_data = super().clean()
        primary_email = cleaned_data.get("primary_email") or ""
        additional_emails = cleaned_data.get("additional_emails_text") or []
        matches = find_profiles_by_emails(
            [primary_email, *additional_emails], exclude_pk=self.instance.pk
        )
        primary_key = normalize_email(primary_email)
        for judge, matched_keys in matches:
            field = (
                "primary_email"
                if primary_key in matched_keys
                else "additional_emails_text"
            )
            self.add_error(
                field,
                format_html(
                    gettext(
                        'Profil s emailom {email} už existuje: <a href="{url}">{name}</a>.'
                    ),
                    email=matched_keys[0],
                    url=reverse("judge_detail", args=[judge.public_id]),
                    name=judge.name,
                ),
            )
        return cleaned_data


class AccreditationActionForm(forms.Form):
    note = forms.CharField(
        label=_("Poznámka"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": _("Interná poznámka")}),
    )


class AccreditationProposalForm(forms.Form):
    proposal_note = forms.CharField(
        label=_("Poznámka k návrhu"),
        required=False,
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": _("Prečo navrhuješ zvýšenie?")}
        ),
    )


class AccreditationProposalDecisionForm(forms.Form):
    decision_note = forms.CharField(
        label=_("Komentár"),
        required=False,
        widget=forms.Textarea(
            attrs={"rows": 3, "placeholder": _("Komentár k rozhodnutiu")}
        ),
    )


class BulkAccreditationForm(forms.Form):
    ACTION_INCREASE = "increase"
    ACTION_DECREASE = "decrease"
    ACTION_SUSPEND = "suspend"
    ACTION_RESTORE = "restore"
    ACTION_CHOICES = [
        (ACTION_INCREASE, _("Navrhnúť zvýšenie o 1 stupeň")),
        (ACTION_DECREASE, _("Znížiť o 1. stupeň")),
        (ACTION_SUSPEND, _("Pozastaviť akreditáciu")),
        (ACTION_RESTORE, _("Obnoviť akreditáciu")),
    ]

    judges = forms.ModelMultipleChoiceField(
        label=_("Profily"),
        queryset=JudgeProfile.objects.none(),
        error_messages={"required": _("Vyber aspoň jeden záznam.")},
    )
    action = forms.ChoiceField(
        label=_("Akcia"),
        choices=[("", _("Vyber akciu"))] + ACTION_CHOICES,
        help_text=_(
            "Zvýšenie stupňa sa vytvorí ako návrh, o ktorom rozhoduje komisia."
        ),
    )
    note = forms.CharField(
        label=_("Poznámka"),
        required=False,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": _("Interná poznámka k hromadnej zmene"),
            }
        ),
    )

    def __init__(self, *args, judge_queryset=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["judges"].queryset = (
            judge_queryset if judge_queryset is not None else JudgeProfile.objects.none()
        )


class ComplaintForm(forms.ModelForm):
    class Meta:
        model = Complaint
        fields = ["club", "complaint_date", "description", "status"]
        widgets = {
            "club": forms.TextInput(attrs={"placeholder": _("Klub / zdroj")}),
            "complaint_date": forms.DateInput(attrs={"type": "date"}),
            "description": forms.Textarea(
                attrs={"rows": 3, "placeholder": _("Stručný popis sťažnosti")}
            ),
        }


class ManualFeedbackForm(forms.Form):
    source_created_at = forms.DateTimeField(
        label=_("Dátum záznamu"),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"],
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
    )
    tournament = forms.ModelChoiceField(
        label=_("Turnaj"),
        queryset=Tournament.objects.none(),
    )
    round_abbreviation = forms.CharField(label=_("Kolo skratka"), required=False)
    round_name = forms.CharField(label=_("Kolo názov"), required=False)
    debate_id = forms.IntegerField(label=_("Debate ID"), required=False)
    target_judge_role = forms.CharField(label=_("Rola hodnoteného profilu"), required=False)
    source_judge_profile = forms.ModelChoiceField(
        label=_("Profil pre posudzovanie"),
        queryset=JudgeProfile.objects.none(),
        required=False,
        error_messages={
            "invalid_choice": _("Vybraný profil nemá oprávnenie na cieľový stupeň."),
        },
    )
    source_display_name = forms.CharField(
        label=_("Zdroj / tím"),
        required=False,
        widget=forms.TextInput(attrs={"placeholder": _("Napr. Gymnázium 1")}),
    )
    adjudicator_assessment = forms.ChoiceField(
        label=_("Posudok"),
        choices=[("", "---------"), *Feedback.ASSESSMENT_CHOICES],
        required=False,
    )
    confirmed = forms.BooleanField(label=_("Potvrdené"), required=False, initial=True)
    ignored = forms.BooleanField(label=_("Ignorované"), required=False)
    comment = forms.CharField(
        label=_("Komentár"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 4}),
    )
    answers_json = forms.CharField(
        label=_("Odpovede JSON"),
        required=False,
        widget=forms.Textarea(attrs={"rows": 9, "class": "mono"}),
        help_text=_("Voliteľné. Ak je vyplnené, uloží sa presne tento zoznam odpovedí."),
    )

    def __init__(
        self,
        *args,
        judge=None,
        source_type=Feedback.SOURCE_TEAM,
        current_source_judge=None,
        simple_adjudicator=False,
        **kwargs,
    ):
        super().__init__(*args, **kwargs)
        self.judge = judge
        self.source_type = source_type
        self.simple_adjudicator = (
            simple_adjudicator and source_type == Feedback.SOURCE_ADJUDICATOR
        )
        self.assessment_target_level = judge.next_accreditation_level if judge else None
        self.fields["tournament"].queryset = Tournament.objects.order_by("-season", "name")
        source_judges = self.eligible_source_judges(current_source_judge)
        self.fields["source_judge_profile"].queryset = source_judges

        if source_type == Feedback.SOURCE_ADJUDICATOR:
            self.fields["source_created_at"].label = _("Dátum posudku")
            self.fields["comment"].label = _("Odôvodnenie posudku")
            self.fields["comment"].widget.attrs.setdefault(
                "placeholder",
                _("Stručne vysvetli, prečo bol posudok pozitívny, neutrálny alebo negatívny."),
            )
            self.fields["source_display_name"].required = False
            self.fields["adjudicator_assessment"].required = True
            self.fields["source_judge_profile"].required = True
            if self.simple_adjudicator:
                self.fields["comment"].required = True
                self.fields["confirmed"].initial = True
                self.fields["ignored"].initial = False
            target_label = (
                gettext("%(level)s. stupeň") % {"level": self.assessment_target_level}
                if self.assessment_target_level
                else gettext("cieľový stupeň")
            )
            self.fields["source_judge_profile"].help_text = gettext(
                "Zobrazujú sa iba profily s oprávnením na %(target)s."
            ) % {"target": target_label}
        else:
            self.fields["source_display_name"].required = True
            self.fields["source_judge_profile"].widget = forms.HiddenInput()
            self.fields["adjudicator_assessment"].widget = forms.HiddenInput()

    def eligible_source_judges(self, current_source_judge=None):
        if self.source_type != Feedback.SOURCE_ADJUDICATOR or not self.assessment_target_level:
            queryset = JudgeProfile.objects.none()
        else:
            queryset = JudgeProfile.objects.filter(
                active=True,
                accreditation_status=JudgeProfile.ACCREDITATION_ACTIVE,
                assessor_authorizations__active=True,
                assessor_authorizations__target_level=self.assessment_target_level,
            )

        if current_source_judge:
            queryset = JudgeProfile.objects.filter(
                Q(pk__in=queryset.values("pk")) | Q(pk=current_source_judge.pk)
            )
        if self.judge:
            queryset = queryset.exclude(pk=self.judge.pk)
        return queryset.distinct().order_by("name", "primary_email")

    def clean_answers_json(self):
        value = self.cleaned_data.get("answers_json", "").strip()
        if not value:
            return []
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError as exc:
            raise forms.ValidationError(_("Odpovede musia byť platný JSON.")) from exc
        if not isinstance(parsed, list):
            raise forms.ValidationError(_("Odpovede musia byť JSON zoznam."))
        for item in parsed:
            if not isinstance(item, dict):
                raise forms.ValidationError(_("Každá odpoveď musí byť JSON objekt."))
        return parsed

    def clean(self):
        cleaned = super().clean()
        source_judge = cleaned.get("source_judge_profile")
        if (
            self.source_type == Feedback.SOURCE_ADJUDICATOR
            and self.judge
            and source_judge
            and source_judge.pk == self.judge.pk
        ):
            self.add_error("source_judge_profile", _("Profil pre posudzovanie nemôže byť rovnaký ako hodnotený profil."))
        if self.source_type == Feedback.SOURCE_ADJUDICATOR and not self.assessment_target_level:
            self.add_error(
                "source_judge_profile",
                _("Profil je už na najvyššom stupni, preto nemá cieľový stupeň pre nový posudok."),
            )
        if not cleaned.get("answers_json") and not cleaned.get("comment"):
            self.add_error("comment", _("Vyplň komentár alebo odpovede JSON."))
        return cleaned


def feedback_answers_initial(feedback):
    return json.dumps(
        [
            {
                "question_reference": answer.question_reference,
                "question_text": answer.question_text,
                "answer_type": answer.answer_type,
                "raw_value": answer.raw_value,
                "value": answer.normalized_value,
            }
            for answer in feedback.answers.all()
        ],
        ensure_ascii=False,
        indent=2,
    )


def feedback_form_initial(feedback):
    created_at = feedback.source_created_at or feedback.confirmed_at or timezone.now()
    if timezone.is_aware(created_at):
        created_at = timezone.localtime(created_at)
    comment_answer = (
        feedback.answers.filter(question_reference__in=["assessment_comment", "comment"])
        .order_by("id")
        .first()
    )
    comment_value = ""
    if comment_answer:
        comment_value = comment_answer.normalized_value
        if not isinstance(comment_value, str):
            comment_value = json.dumps(comment_value, ensure_ascii=False)
    return {
        "source_created_at": created_at.strftime("%Y-%m-%dT%H:%M"),
        "tournament": feedback.tournament_id,
        "round_abbreviation": feedback.round_abbreviation,
        "round_name": feedback.round_name,
        "debate_id": feedback.debate_id,
        "target_judge_role": feedback.target_judge_role,
        "source_judge_profile": feedback.source_judge_profile_id,
        "source_display_name": feedback.source_display_name,
        "adjudicator_assessment": feedback.adjudicator_assessment,
        "confirmed": feedback.confirmed,
        "ignored": feedback.ignored,
        "comment": comment_value,
        "answers_json": feedback_answers_initial(feedback),
    }
