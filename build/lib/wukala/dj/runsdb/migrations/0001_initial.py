# Initial migration for the runsdb mirror (M85), matching models.py.
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True

    dependencies = []

    operations = [
        migrations.CreateModel(
            name="Run",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("run_id", models.CharField(max_length=64, unique=True)),
                ("idea", models.TextField()),
                ("status", models.CharField(db_index=True, max_length=16)),
                ("stack", models.CharField(blank=True, db_index=True, max_length=32)),
                ("client_name", models.CharField(blank=True, max_length=128)),
                ("run_dir", models.CharField(max_length=300)),
                ("created_at", models.DateTimeField()),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={"ordering": ["-created_at"]},
        ),
        migrations.CreateModel(
            name="Stage",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("stage", models.CharField(max_length=32)),
                ("role", models.CharField(blank=True, max_length=32)),
                ("model", models.CharField(blank=True, max_length=128)),
                ("status", models.CharField(max_length=16)),
                ("attempts", models.IntegerField(default=0)),
                ("validation_retries", models.IntegerField(default=0)),
                ("summary", models.TextField(blank=True)),
                ("tokens_prompt", models.IntegerField(default=0)),
                ("tokens_completion", models.IntegerField(default=0)),
                ("started_at", models.DateTimeField(blank=True, null=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
                ("run", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="stages", to="runsdb.run")),
            ],
            options={"ordering": ["id"]},
        ),
        migrations.CreateModel(
            name="Artifact",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("name", models.CharField(max_length=128)),
                ("path", models.CharField(max_length=300)),
                ("size", models.BigIntegerField(default=0)),
                ("run", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="artifacts", to="runsdb.run")),
            ],
        ),
        migrations.AddConstraint(
            model_name="stage",
            constraint=models.UniqueConstraint(fields=("run", "stage"), name="runsdb_stage_unique_per_run"),
        ),
        migrations.AddConstraint(
            model_name="artifact",
            constraint=models.UniqueConstraint(fields=("run", "name"), name="runsdb_artifact_unique_per_run"),
        ),
    ]
