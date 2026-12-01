from django.db import migrations


def update_room_capacities(apps, schema_editor):
    Room = apps.get_model('rooms', 'Room')
    database = schema_editor.connection.alias
    Room.objects.using(database).filter(room_number='104').update(capacity=3)
    Room.objects.using(database).filter(room_number='105').update(capacity=4)


class Migration(migrations.Migration):

    dependencies = [
        ('rooms', '0002_alter_hostelblock_options_alter_room_unique_together_and_more'),
    ]

    operations = [
        migrations.RunPython(update_room_capacities, migrations.RunPython.noop),
    ]
