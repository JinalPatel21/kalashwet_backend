from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("accounting", "0003_metal_silver"),
    ]

    operations = [
        migrations.AddField(
            model_name="expense",
            name="extra",
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
