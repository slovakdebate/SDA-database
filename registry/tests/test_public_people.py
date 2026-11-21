"""Public Ľudia: the people list and person pages, gated by Zverejňovanie."""

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from registry.api.ingest import results
from registry.models import Institution, JudgeProfile, Person, TeamMember, Tournament, TournamentAdjudicator
from registry.tests.test_api_results import example_payload
from registry.tests.test_public_tournaments import configure


PEOPLE = dict(tournaments=True, person_pages=True)


class PublicPeopleTests(TestCase):
    def setUp(self):
        self.tournament = results.ingest(example_payload(), "results-1").obj
        self.list_url = reverse("person_list")
        self.a1 = TeamMember.objects.get(tournament=self.tournament, name="Speaker A1").person
        self.a2 = TeamMember.objects.get(tournament=self.tournament, name="Speaker A2").person
        self.chair = TournamentAdjudicator.objects.get(tournament=self.tournament, name="Chair Judge").person

    def url(self, person, **params):
        url = reverse("person_detail", args=[person.public_id])
        return url + ("?" + "&".join(f"{k}={v}" for k, v in params.items()) if params else "")

    def staff(self):
        admin = get_user_model().objects.create_user("admin", password="pw-123456789")
        admin.groups.add(Group.objects.get(name="superadmin"))
        self.client.force_login(admin)
        return admin

    # Gating

    def test_person_pages_off_is_404(self):
        configure(tournaments=True)
        self.assertEqual(self.client.get(self.list_url).status_code, 404)
        self.assertEqual(self.client.get(self.url(self.a1)).status_code, 404)

    def test_private_site_sends_visitors_to_login(self):
        configure(site_public=False, **PEOPLE)
        response = self.client.get(self.list_url)
        self.assertRedirects(response, f"{reverse('login')}?next={self.list_url}", fetch_redirect_response=False)

    def test_signed_in_audience(self):
        configure(tournaments=True, person_pages="signed_in")
        self.assertEqual(self.client.get(self.list_url).status_code, 404)
        user = get_user_model().objects.create_user("reader", password="pw-123456789")
        self.client.force_login(user)
        self.assertContains(self.client.get(self.list_url), "Speaker A1")

    def test_menu_and_home_list_people_only_when_visible(self):
        configure(tournaments=True)
        home = self.client.get(reverse("public_home"))
        self.assertNotContains(home, self.list_url)
        configure(**PEOPLE)
        home = self.client.get(reverse("public_home"))
        self.assertContains(home, f'href="{self.list_url}"')
        self.assertContains(home, "Debatéri a rozhodcovia")

    # The list

    def test_list_shows_debaters_and_judges_but_never_anonymous_or_hidden(self):
        configure(**PEOPLE)
        Person.objects.filter(pk=self.chair.pk).update(hide_name_publicly=True)
        response = self.client.get(self.list_url)
        self.assertContains(response, "Speaker A1")
        self.assertContains(response, "Panel Judge")
        self.assertContains(response, "Rozhodca")
        self.assertContains(response, "Alfa A")  # the season team name
        self.assertNotContains(response, "Speaker A2")
        self.assertNotContains(response, "Chair Judge")
        self.assertNotContains(response, str(self.a2.public_id))

    def test_staff_see_hidden_people_with_a_marker(self):
        configure(**PEOPLE)
        self.staff()
        response = self.client.get(self.list_url)
        self.assertContains(response, "Speaker A2")
        self.assertContains(response, "skryté verejne")

    def test_list_never_names_institutions(self):
        configure(**PEOPLE, judge_list=True)
        Institution.objects.filter(tournament=self.tournament).update(name="Inštitúcia Omega")
        self.assertNotContains(self.client.get(self.list_url), "Omega")
        self.assertNotContains(self.client.get(self.url(self.a1)), "Omega")
        self.assertNotContains(self.client.get(self.url(self.chair, tab="rozhodca")), "Omega")

    def test_search_role_and_season_filters(self):
        configure(**PEOPLE)
        found = self.client.get(self.list_url, {"q": "speáker a1"})
        self.assertContains(found, "Speaker A1")
        self.assertNotContains(found, "Speaker B1")
        judges = self.client.get(self.list_url, {"rola": "rozhodcovia"})
        self.assertContains(judges, "Panel Judge")
        self.assertNotContains(judges, "Speaker B1")
        Tournament.objects.filter(pk=self.tournament.pk).update(season="2025/2026")
        Tournament.objects.create(
            source_system="t", tabbycat_id=999, slug="x", name="Other", season="2026/2027",
            results_imported_at=self.tournament.results_imported_at,
        )
        latest = self.client.get(self.list_url)
        self.assertNotContains(latest, "Speaker B1")
        everything = self.client.get(self.list_url, {"sezona": "vsetky"})
        self.assertContains(everything, "Speaker B1")
        older = self.client.get(self.list_url, {"sezona": "2025-2026"})
        self.assertContains(older, "Speaker B1")

    def test_team_search(self):
        configure(**PEOPLE)
        response = self.client.get(self.list_url, {"tim": "alfa a"})
        self.assertContains(response, "Speaker A1")
        self.assertNotContains(response, "Speaker B1")
        self.assertNotContains(response, "Panel Judge")
        by_tournament_name = self.client.get(self.list_url, {"tim": "Gymnazium Beta C"})
        self.assertContains(by_tournament_name, "Speaker C1")
        self.assertNotContains(by_tournament_name, "Speaker A1")
        self.assertNotContains(by_tournament_name, "Speaker D1")

    def test_hidden_tournament_people_are_not_listed(self):
        configure(**PEOPLE)
        Tournament.objects.filter(pk=self.tournament.pk).update(publication=Tournament.PUBLICATION_HIDDEN)
        self.assertNotContains(self.client.get(self.list_url), "Speaker A1")
        self.assertEqual(self.client.get(self.url(self.a1)).status_code, 404)

    def test_registry_judges_only_with_judge_list(self):
        configure(**PEOPLE)
        judge = JudgeProfile.objects.create(name="Registry Only Judge", accreditation_level=2)
        self.assertNotContains(self.client.get(self.list_url), "Registry Only Judge")
        configure(**PEOPLE, judge_list=True)
        self.assertContains(self.client.get(self.list_url), "Registry Only Judge")
        profile = self.client.get(self.url(judge.person))
        self.assertContains(profile, "Akreditácia: 2. stupeň, aktívna")

    # The profile

    def test_anonymous_and_hidden_people_have_no_public_page(self):
        configure(**PEOPLE)
        self.assertEqual(self.client.get(self.url(self.a2)).status_code, 404)
        Person.objects.filter(pk=self.a1.pk).update(hide_name_publicly=True)
        self.assertEqual(self.client.get(self.url(self.a1)).status_code, 404)
        self.staff()
        response = self.client.get(self.url(self.a1))
        self.assertContains(response, "požiadala o skrytie mena")

    def test_staff_see_anonymous_people_with_a_marker(self):
        configure(**PEOPLE)
        self.staff()
        response = self.client.get(self.url(self.a2))
        self.assertContains(response, "Tabbycat túto osobu označil ako anonymnú")
        self.assertContains(response, "anonymný v Tabbycate")

    def test_debater_tab_without_careers_lists_only_tournaments_and_teams(self):
        configure(**PEOPLE)
        response = self.client.get(self.url(self.a1))
        self.assertContains(response, 'aria-current="page">Debatér</a>')
        self.assertContains(response, "Kariéra debatéra po sezónach")
        self.assertContains(response, "Results Open")
        self.assertContains(response, reverse("tournament_detail", args=[self.tournament.pk]))
        self.assertContains(response, "Gymnázium Alfa A")
        self.assertNotContains(response, "Výhry – prehry")
        self.assertNotContains(response, "timeline-record")

    def test_debater_careers_and_scores_follow_their_categories(self):
        configure(**PEOPLE, debater_careers=True)
        response = self.client.get(self.url(self.a1))
        self.assertContains(response, "Výhry – prehry")
        self.assertContains(response, "timeline-record")
        self.assertNotContains(response, "Priemer rečníckych bodov")
        self.assertNotContains(response, "tím 1.")  # no team rank without the team tab
        configure(**PEOPLE, debater_careers=True, speaker_scores=True, team_tab=True)
        response = self.client.get(self.url(self.a1))
        self.assertContains(response, "Priemer rečníckych bodov")
        self.assertContains(response, "tím 1.")  # team rank from the team tab

    def test_judge_tab_shows_debates_but_accreditation_only_with_judge_list(self):
        configure(**PEOPLE)
        response = self.client.get(self.url(self.chair, tab="rozhodca"))
        self.assertContains(response, 'aria-current="page">Rozhodca</a>')
        self.assertContains(response, "Rozhodované turnaje po sezónach")
        self.assertContains(response, "Rozhodované debaty")
        self.assertNotContains(response, "Akreditácia")
        configure(**PEOPLE, judge_list=True)
        response = self.client.get(self.url(self.chair, tab="rozhodca"))
        self.assertContains(response, "Akreditácia: 0. stupeň")

    def test_judge_page_never_shows_assessments(self):
        from registry.models import Feedback

        configure(**PEOPLE, judge_list=True)
        judge = JudgeProfile.objects.get(person=self.chair)
        Feedback.objects.create(
            source_system="t", source_feedback_id="1", idempotency_key="fb-1", judge_profile=judge,
            source_display_name="Secret Assessor", raw_payload_hash="x", tournament=self.tournament,
        )
        response = self.client.get(self.url(self.chair, tab="rozhodca"))
        self.assertNotContains(response, "Secret Assessor")
        self.assertNotContains(response, reverse("judge_detail", args=[judge.public_id]))

    def test_merged_person_redirects(self):
        configure(**PEOPLE)
        old = Person.objects.create(name="Old Record", merged_into=self.a1)
        response = self.client.get(self.url(old))
        self.assertRedirects(response, self.url(self.a1), fetch_redirect_response=False)

    # Links from tournament pages

    def test_tournament_pages_link_visible_people_only(self):
        configure(tournaments=True, team_tab=True, adjudicators=True)
        response = self.client.get(reverse("tournament_detail", args=[self.tournament.pk]))
        self.assertNotContains(response, self.url(self.a1))
        configure(tournaments=True, team_tab=True, adjudicators=True, person_pages=True)
        response = self.client.get(reverse("tournament_detail", args=[self.tournament.pk]))
        self.assertContains(response, f'href="{self.url(self.a1)}"')
        self.assertNotContains(response, str(self.a2.public_id))
        judges = self.client.get(reverse("tournament_detail", args=[self.tournament.pk]), {"tab": "rozhodcovia"})
        self.assertContains(judges, f'href="{self.url(self.chair)}"')

    def test_season_break_comes_from_the_published_snapshot(self):
        from registry.models import SeasonBreakSnapshot

        SeasonBreakSnapshot.objects.create(
            source_system="t", source_season_id=1, name="SDL", league_name="SDL", league_slug="sdl",
            season="2026/2027",
            snapshot={"regions": [{"id": 4, "name": "Západ", "ranking": [
                {"rank": 2, "team": "Alfa A", "team_id": 18, "advancing": True},
            ]}]},
        )
        configure(**PEOPLE, debater_careers=True)
        self.assertNotContains(self.client.get(self.url(self.a1)), "Sezónny postup")
        configure(**PEOPLE, debater_careers=True, league_standings=True)
        response = self.client.get(self.url(self.a1))
        self.assertContains(response, "Sezónny postup")
        self.assertContains(response, "Západ: 2. miesto")
        self.assertContains(response, "postupuje")


class OwnProfileTests(TestCase):
    """Môj profil: the person page in self mode."""

    def setUp(self):
        self.tournament = results.ingest(example_payload(), "results-1").obj
        self.a1 = TeamMember.objects.get(tournament=self.tournament, name="Speaker A1").person
        self.a2 = TeamMember.objects.get(tournament=self.tournament, name="Speaker A2").person
        self.chair = TournamentAdjudicator.objects.get(tournament=self.tournament, name="Chair Judge").person

    def login_as(self, person, *, judge=False):
        from registry.models import UserJudgeProfileClaim, UserPersonClaim

        user = get_user_model().objects.create_user(f"user-{person.pk}", password="pw-123456789")
        if judge:
            UserJudgeProfileClaim.objects.create(user=user, judge_profile=JudgeProfile.objects.get(person=person))
        else:
            UserPersonClaim.objects.create(user=user, person=person)
        self.client.force_login(user)
        return user

    def test_debater_sees_own_career_even_when_nothing_is_published(self):
        configure(tournaments=True)
        self.login_as(self.a2)  # anonymous in Tabbycat
        response = self.client.get(reverse("account_profile"))
        self.assertContains(response, "Speaker A2")
        self.assertContains(response, "Results Open")
        self.assertContains(response, "Výhry – prehry")
        self.assertContains(response, "Priemer rečníckych bodov")
        self.assertNotContains(response, "?tab=rozhodca")
        self.assertNotContains(response, "?tab=posudky")
        # The public page of the same person stays closed to others.
        self.client.logout()
        self.assertEqual(self.client.get(reverse("person_detail", args=[self.a2.public_id])).status_code, 404)

    def test_own_public_page_and_other_people(self):
        configure(tournaments=True)
        self.login_as(self.a1)
        own = self.client.get(reverse("person_detail", args=[self.a1.public_id]))
        self.assertContains(own, "Toto si ty: Môj profil")
        self.assertEqual(self.client.get(reverse("person_detail", args=[self.a2.public_id])).status_code, 404)

    def test_hidden_tournaments_stay_hidden_from_their_own_people(self):
        Tournament.objects.filter(pk=self.tournament.pk).update(publication=Tournament.PUBLICATION_HIDDEN)
        self.login_as(self.a1)
        response = self.client.get(reverse("account_profile"))
        self.assertNotContains(response, "Results Open")

    def test_judge_who_debated_sees_career_accreditation_and_assessments(self):
        configure(tournaments=True)
        member = TeamMember.objects.get(tournament=self.tournament, name="Speaker B1")
        TeamMember.objects.filter(pk=member.pk).update(person=self.chair)
        self.login_as(self.chair, judge=True)
        response = self.client.get(reverse("account_profile"))
        self.assertContains(response, 'href="?tab=debater"')
        self.assertContains(response, 'href="?tab=rozhodca"')
        self.assertContains(response, 'href="?tab=posudky"')
        judge_tab = self.client.get(reverse("account_profile"), {"tab": "rozhodca"})
        self.assertContains(judge_tab, "Stav akreditácie")
        self.assertContains(judge_tab, "Platné pozitívne posudky")
        self.assertContains(judge_tab, "0 / 4")
        assessments = self.client.get(reverse("account_profile"), {"tab": "posudky"})
        self.assertContains(assessments, "Aktuálne posudky o profile")


class SpeakerAverageTests(TestCase):
    """The career average follows Tabbycat's speaker tab, not raw panel totals."""

    def setUp(self):
        self.tournament = results.ingest(example_payload(), "results-1").obj
        self.member = TeamMember.objects.get(tournament=self.tournament, name="Speaker A1")
        self.url = reverse("person_detail", args=[self.member.person.public_id])
        configure(tournaments=True, person_pages=True, debater_careers=True, speaker_scores=True)

    def average(self):
        html = self.client.get(self.url).content.decode()
        return html.split("Priemer rečníckych bodov</span> <strong>")[1].split("<")[0] if "Priemer rečníckych bodov" in html else None

    def test_uses_the_speaker_tab_average(self):
        from registry.models import SpeakerStanding

        SpeakerStanding.objects.filter(member=self.member, kind="substantive", speaker_category=None).update(
            metrics={"average": 21.86, "count": 2}
        )
        self.assertEqual(self.average(), "21,86")

    def counted(self, divide):
        from registry.models import Speech

        speeches = Speech.objects.filter(
            member=self.member, reply=False, ghost=False, debate_team__debate__round__stage="preliminary"
        ).select_related("debate_team")
        expected = sum(s.score / ((s.debate_team.votes_possible or 1) if divide else 1) for s in speeches) / len(speeches)
        # floatformat:"-2": two decimals unless the value is whole.
        return str(int(expected)) if expected == int(expected) else f"{expected:.2f}".replace(".", ",")

    def test_without_the_tab_sda_panels_are_divided_by_their_votes(self):
        from registry.models import SpeakerStanding

        # Every SDA tournament is weighted to three, also when the export does not say so.
        SpeakerStanding.objects.filter(member=self.member).delete()
        self.assertEqual(self.average(), self.counted(divide=True))
        self.tournament.format["adjudicator_weighting"] = "weighted-to-three"
        self.tournament.save()
        self.assertEqual(self.average(), self.counted(divide=True))

    def test_tabbycat_default_weighting_keeps_raw_scores(self):
        from registry.models import SpeakerStanding

        SpeakerStanding.objects.filter(member=self.member).delete()
        self.tournament.format["adjudicator_weighting"] = "tabbycat-default"
        self.tournament.save()
        self.assertEqual(self.average(), self.counted(divide=False))

    def test_import_keeps_the_weighting(self):
        payload = example_payload()
        payload["tournament"]["format"]["adjudicator_weighting"] = "weighted-to-three"
        tournament = results.ingest(payload, "results-2").obj
        self.assertEqual(tournament.format["adjudicator_weighting"], "weighted-to-three")
