import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("registry", "0038_link_unlinked_activity_records"),
    ]

    operations = [
        migrations.AlterField(
            model_name="judgeactivitytournament",
            name="tournament",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="activity_records",
                to="registry.tournament",
            ),
        ),
        migrations.RemoveField(model_name="judgeactivitytournament", name="activity_season"),
        migrations.RemoveField(model_name="judgeactivitytournament", name="activity_region"),
        migrations.RemoveField(model_name="judgeactivitytournament", name="season"),
        migrations.RemoveField(model_name="judgeactivitytournament", name="is_fsdl"),
    ]
