from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0002_alter_studentprofile_options_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='studentprofile',
            name='cooling_off_override',
            field=models.BooleanField(
                default=False,
                help_text='Allow this student to exchange rooms regardless of the cooling-off period.',
            ),
        ),
    ]
