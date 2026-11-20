"""Person: the identity shared by judges and debaters."""

import importlib

from django.apps import apps
from django.test import TestCase

from registry.models import JudgeProfile, Person, PersonEmail, PersonIdentifier
from registry.people import merge_persons, resolve_person
from registry.services import merge_judge_profiles

backfill_migration = importlib.import_module("registry.migrations.0029_backfill_people")


class JudgeSyncTests(TestCase):
    def test_new_judge_gets_a_person_with_the_same_public_id(self):
        judge = JudgeProfile.objects.create(
            name="Anna Nováková",
            primary_email="anna@example.com",
            additional_emails=["anna.alt@example.com"],
            external_id="judge-42",
        )

        person = judge.person
        self.assertEqual(person.public_id, judge.public_id)
        self.assertEqual(person.name, "Anna Nováková")
        self.assertEqual(person.normalized_name, "anna novakova")
        self.assertEqual(
            sorted(person.emails.values_list("normalized_email", flat=True)),
            ["anna.alt@example.com", "anna@example.com"],
        )
        self.assertTrue(
            person.identifiers.filter(kind=PersonIdentifier.KIND_JUDGE_EXTERNAL_ID, value="judge-42").exists()
        )

    def test_identity_edits_follow_but_other_emails_stay(self):
        judge = JudgeProfile.objects.create(
            name="Anna", primary_email="anna@example.com", additional_emails=["old@example.com"]
        )
        PersonEmail.objects.create(person=judge.person, email="tabbycat@example.com", origin=PersonEmail.ORIGIN_API)

        judge.name = "Anna Nová"
        judge.additional_emails = ["new@example.com"]
        judge.save()

        person = Person.objects.get(pk=judge.person_id)
        self.assertEqual(person.name, "Anna Nová")
        self.assertEqual(
            sorted(person.emails.values_list("normalized_email", flat=True)),
            ["anna@example.com", "new@example.com", "tabbycat@example.com"],
        )

    def test_non_identity_saves_do_not_touch_the_person(self):
        judge = JudgeProfile.objects.create(name="Anna")
        with self.assertNumQueries(1):
            judge.save(update_fields=["active", "updated_at"])

    def test_merging_judges_merges_their_people(self):
        source = JudgeProfile.objects.create(name="Anna N.", primary_email="anna@example.com")
        target = JudgeProfile.objects.create(name="Anna Nováková", primary_email="anna.n@example.com")
        source_person = source.person

        merge_judge_profiles(source, target)

        source_person.refresh_from_db()
        self.assertEqual(source_person.merged_into, target.person)
        self.assertIn(
            "anna@example.com",
            set(target.person.emails.values_list("normalized_email", flat=True)),
        )


class ResolvePersonTests(TestCase):
    def resolve(self, **kwargs):
        defaults = {"source_system": "tabbycat-sda", "kind": PersonIdentifier.KIND_SPEAKER}
        return resolve_person(**defaults, **kwargs)

    def test_new_speaker_is_created_and_found_again_by_its_id(self):
        first = self.resolve(source_id=9001, name="Eva Nová", email="eva@example.com")
        again = self.resolve(source_id=9001, name="Eva Nová-Kráľová", email="")

        self.assertEqual(first.pk, again.pk)
        self.assertFalse(hasattr(first, "judge_profile"))

    def test_debating_judge_is_recognised_by_email(self):
        judge = JudgeProfile.objects.create(name="Peter Kováč", primary_email="peter@example.com")

        person = self.resolve(source_id=1, name="Peter Kovac", email="PETER@example.com")

        self.assertEqual(person, judge.person)

    def test_unique_accent_insensitive_name_matches(self):
        existing = Person.objects.create(name="Ľubica Šťastná")
        self.assertEqual(self.resolve(source_id=2, name="Lubica Stastna"), existing)

    def test_shared_email_is_not_used_to_match(self):
        parent_email = "rodina@example.com"
        sibling_a = Person.objects.create(name="Ján Malý")
        sibling_b = Person.objects.create(name="Juraj Malý")
        for sibling in (sibling_a, sibling_b):
            PersonEmail.objects.create(person=sibling, email=parent_email)

        person = self.resolve(source_id=3, name="Jakub Malý", email=parent_email)

        self.assertNotIn(person, (sibling_a, sibling_b))

    def test_same_name_twice_is_not_guessed(self):
        Person.objects.create(name="Eva Nová")
        Person.objects.create(name="Eva Nová")
        person = self.resolve(source_id=4, name="Eva Nová")
        self.assertEqual(Person.objects.filter(normalized_name="eva nova").count(), 3)
        self.assertTrue(person.identifiers.filter(value="4").exists())

    def test_merged_person_resolves_to_the_target(self):
        source = self.resolve(source_id=5, name="Eva N.")
        target = Person.objects.create(name="Eva Nová")
        merge_persons(source, target)

        self.assertEqual(self.resolve(source_id=5, name="Eva N."), target)


class BackfillMigrationTests(TestCase):
    def test_existing_judges_get_people(self):
        judge = JudgeProfile.objects.create(
            name="Starý Profil", primary_email="stary@example.com", external_id="judge-1"
        )
        JudgeProfile.objects.filter(pk=judge.pk).update(person=None)
        Person.objects.all().delete()

        backfill_migration.backfill(apps, None)

        judge.refresh_from_db()
        self.assertEqual(judge.person.public_id, judge.public_id)
        self.assertEqual(judge.person.normalized_name, "stary profil")
        self.assertEqual(list(judge.person.emails.values_list("origin", flat=True)), ["judge_profile"])
